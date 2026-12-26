# SPDX-License-Identifier: AGPL-3.0-or-later
"""The station's modem on its sound card (T7.8; decision 0119).

``StationModem`` puts together what the station sends and hears through: the
Pyrsos-DATAC adapter, the sound card under it, the port that joins them to the
transmit controller, and the station's runtime. Its ``run`` keeps the card open.

**The card.** It is looked for by its identity, opened itself, and looked at once
more, since numbers can change between the two. A card that is missing, in use,
unusable or not certain leaves the modem unavailable with the reason in the fault
log, and is tried again after a pause that doubles up to a limit. A card that is
lost is a fault at once: the adapter fails its job, the controller releases PTT by
its one rule, and the card is tried again in the same way. Nothing is keyed until
the modem has assessed the channel again.

**Where it may send.** The station's bursts are authorized on the one frequency the
operator chose, within the modem's passband above the dial, and nowhere else. While
the dial is elsewhere, or none was chosen, the station is paused.

**The levels** of the card (``levels.py``) are set each time it is opened, and the one
it hears at is found while it is open. The burst
that tests them is sent here, through the port, and the runtime knows nothing of it.
"""

from __future__ import annotations

import asyncio
import random
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from pyrsos.adapters.datac import profile
from pyrsos.adapters.datac.adapter import DatacAdapter
from pyrsos.adapters.datac.codec2 import Codec2, Codec2Error
from pyrsos.adapters.sound import AudioDevice
from pyrsos.codec.clock import Clock
from pyrsos.codec.frames import QsyCandidate
from pyrsos.codec.registry import Capability
from pyrsos.codec.tlv import Tlv
from pyrsos.gateway.config import GatewayConfig, ModemConfig
from pyrsos.gateway.devices import DeviceRef
from pyrsos.gateway.im import PYRSOS_IM, ImService
from pyrsos.gateway.levels import Kept, Levels, Mixers, burst_for_test
from pyrsos.gateway.link import fitted, qsy_within_timing
from pyrsos.gateway.logs import FaultLog
from pyrsos.gateway.radio.station import STATION_CHANNEL
from pyrsos.gateway.sound.alsa import AlsaError, Pcm, UnusableDevice
from pyrsos.gateway.sound.cards import CardError, held_message, pcm_name
from pyrsos.gateway.sound.device import UNCERTAINTY_MS, SoundDevice, Stream
from pyrsos.gateway.sound.volume import AlsaMixer
from pyrsos.gateway.stationport import StationPort
from pyrsos.gateway.txcontrol import LoopScheduler, TxController, TxRequest, run_now
from pyrsos.link_api import AdapterEvent, JobEvent, JobState, TxJob
from pyrsos.state import AppSupport, StationConfig
from pyrsos.state.qsy import QsyConfig
from pyrsos.state.session import Phase
from pyrsos.transport.halves import HalfHistory, HalfStore
from pyrsos.transport.runtime import RuntimeConfig, StationRuntime

FAULT = "modem"
ENDED = frozenset({JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED})
SETTLE_S = 0.5  # after a move, before the station sends or trusts what it hears; T7.10
DEVICE_MS = 300  # for the sound to reach the radio and its end to be sure; T7.10
FIRST_PAUSE_S, MAX_PAUSE_S = 1.0, 30.0
MAX_RECORD, CREDIT = 20_000, 64
PASSBAND_HZ = (  # of every mode, above the dial
    min(m.audio_hz[0] for m in profile.MODES.values()),
    max(m.audio_hz[1] for m in profile.MODES.values()),
)


class StationStore(HalfStore, Kept, Protocol):
    """The store, as far as the modem needs it."""


class NoDevice:
    """In place of a sound card while there is none; the adapter is closed then."""

    uncertainty_ms = UNCERTAINTY_MS
    measured = False

    def play(
        self,
        audio: bytes,
        lead_samples: int,
        started: Callable[[int], None],
        ended: Callable[[int], None],
    ) -> None:
        raise RuntimeError("there is no sound card")

    def stop(self) -> int:
        return 0


@dataclass
class ModemPort(StationPort):
    """The port of a station on Pyrsos-DATAC and a real radio."""

    adapter: DatacAdapter
    paused: bool = True  # until the operator has chosen a frequency
    narrow_only: bool = False
    # moves the radio's dial for a QSY; False: it is not there (decision 0133)
    move: Callable[[int], Awaitable[bool]] | None = None
    _test: tuple[int, asyncio.Future[bool]] | None = None  # the test burst's job and end

    def __post_init__(self) -> None:
        super().__post_init__()
        self.keep_narrow(False)

    def keep_narrow(self, narrow_only: bool) -> None:
        """Whether the modem keeps to its narrow modes where the station works (decision
        0137). It listens for all of them either way."""
        self.narrow_only = narrow_only
        self.adapter.permit(frozenset(profile.NARROW_BURSTS if narrow_only else profile.MODES))
        if self.runtime is not None:
            self.runtime.link_changed(self.adapter.capabilities)

    def passband_hz(self, job: TxJob) -> tuple[int, int]:
        return self.adapter.audio_hz(job)

    def reserved_ms(self, job: TxJob) -> int:
        return self.adapter.airtime_ms(job) + DEVICE_MS

    def prepare(self, job: TxJob) -> None:
        self.adapter.prepare(job)

    def on_air_ms(self, frame: bytes, robust: bool) -> int:
        return self.adapter.airtime_ms(TxJob((frame,), robust=robust, pollable_last=False))

    def work_on(self, dial_hz: int | None) -> None:
        """The station works on ``dial_hz`` from now on, and only there; None: it is
        paused. What was heard before says nothing about the frequency the dial is on now
        (decision 0116 point 8)."""
        self.paused = dial_hz is None
        allowed: tuple[tuple[int, int], ...] = ()
        if dial_hz is not None:
            self.dial_hz = dial_hz
            allowed = ((dial_hz + PASSBAND_HZ[0], dial_hz + PASSBAND_HZ[1]),)
        policy = self.controller.policy
        bands = {**policy.bands_hz, self.channel_profile: allowed}
        self.controller.policy = replace(policy, bands_hz=bands)
        self.controller.channel_assessed(None, None)
        if self.runtime is not None:
            self.runtime.channel_unknown()
        self.adapter.retuned()

    def retune(self, dial_hz: int) -> None:
        self.controller.spawn(self._retune(dial_hz))

    async def _retune(self, dial_hz: int) -> None:
        moved = self.move is not None and await self.move(dial_hz)
        if moved:
            await asyncio.sleep(SETTLE_S)
        self._retuned(moved and not self.paused)

    async def send_test(self, frame: bytes) -> bool:
        """One burst for the levels (decision 0132), the operator's own act: no hold
        applies, nor the busy detector. True when it went out whole. Raises TxDenied."""
        job = TxJob((frame,), robust=True, pollable_last=False)
        request = TxRequest(
            self.channel_profile,
            self.dial_hz,
            self.passband_hz(job),
            self.reserved_ms(job),
            by_hand=True,
            anyway=True,
        )
        grant = await self.controller.request(request)
        self.prepare(job)
        async with grant:
            ended: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
            self._test = await self.adapter.submit(job), ended
            try:
                whole = await ended
            finally:
                self._test = None
            if not whole:
                self.controller.cut(grant, "the test burst broke off")
        return whole and not grant.cut

    def on_event(self, event: AdapterEvent) -> None:
        if self._test is None or not isinstance(event, JobEvent) or event.job_id != self._test[0]:
            super().on_event(event)
        elif event.state in ENDED and not self._test[1].done():
            self._test[1].set_result(event.state is JobState.COMPLETED)

    def _cut(self) -> None:
        super()._cut()
        if self._test is not None:
            run_now(self.adapter.cancel(self._test[0]))


Streams = tuple[Stream, Stream]  # playback, capture


def open_card(output: DeviceRef, input_: DeviceRef, root: Path = Path("/")) -> Streams:
    """The station's card, both ways. Raises CardError with what to tell the operator."""
    opened: list[Pcm] = []
    try:
        for ref, direction in ((output, "playback"), (input_, "capture")):
            name = pcm_name(ref, direction, root)
            try:
                opened.append(Pcm(name, direction))
            except AlsaError as e:
                if e.held:
                    raise CardError(held_message(ref, name, direction, root)) from e
                raise CardError(f"the sound card {ref.name or ref.id}: {e}") from e
            except UnusableDevice as e:
                raise CardError(str(e)) from e
            if pcm_name(ref, direction, root) != name:
                raise CardError(f"the sound card {ref.name or ref.id} changed as it was opened")
    except BaseException:
        for pcm in opened:
            pcm.close()
        raise
    return opened[0], opened[1]


def card_mixers(output: DeviceRef, input_: DeviceRef, root: Path = Path("/")) -> Mixers:
    """The volumes of the station's card; none for a device that is no card itself."""

    def mixer(ref: DeviceRef, direction: str) -> AlsaMixer | None:
        name = pcm_name(ref, direction, root)
        return AlsaMixer(name.split(",")[0]) if name.startswith("hw:") else None

    return Mixers(mixer(output, "playback"), mixer(input_, "capture"))


def _qsy(config: ModemConfig) -> QsyConfig | None:
    """The station's QSY, when the operator turned it on (decision 0133). What another
    station proposes is accepted only inside his ranges."""
    if not config.qsy:
        return None
    return QsyConfig(
        discovery_hz=0,  # until the operator chooses a frequency: the station is paused
        passband_hz=PASSBAND_HZ,
        credit=CREDIT,
        reachable_hz=config.qsy_ranges,
        authorized=frozenset({STATION_CHANNEL}),
        bands_hz={STATION_CHANNEL: config.qsy_ranges},
    )


class StationModem:
    def __init__(
        self,
        config: GatewayConfig,
        clock: Clock,
        controller: TxController,
        faults: FaultLog,
        store: StationStore,
        find_card: Callable[[DeviceRef, DeviceRef], Streams] = open_card,
        find_mixers: Callable[[DeviceRef, DeviceRef], Mixers] = card_mixers,
        first_pause_s: float = FIRST_PAUSE_S,
    ) -> None:
        """Raises Codec2Error when the modem library cannot be used."""
        Codec2()  # a library that is missing does not come back by itself
        audio = config.audio
        if audio.output is None or audio.input is None:
            raise ValueError("a modem needs both directions of [audio]")
        self._refs = audio.output, audio.input
        self.clock = clock
        self.faults = faults
        self.find_card = find_card
        self.find_mixers = find_mixers
        self.first_pause_s = first_pause_s
        self.unavailable: str | None = "the sound card has not been opened yet"
        loop = asyncio.get_running_loop()

        def defer(call: Callable[[], None]) -> None:
            loop.call_soon(call)

        self.adapter = DatacAdapter(clock, NoDevice(), defer)
        self.port = ModemPort(self.adapter, controller, channel_profile=STATION_CHANNEL)
        qsy = _qsy(config.modem)
        station = StationConfig(
            config.callsign,
            self.adapter.capabilities.profiles,
            Capability.DATAGRAM if qsy is None else Capability.DATAGRAM | Capability.QSY,
            MAX_RECORD,
            CREDIT,
        )
        parameters = tuple(Tlv(*p) for p in ImService.channel_params(config.im_max_text))
        im = AppSupport(PYRSOS_IM, parameters)
        runtime = fitted(
            RuntimeConfig(station, (im,), auto_accept=config.modem.accept_calls, qsy=qsy),
            self.adapter.capabilities,
        )
        runtime, self.qsy_off = qsy_within_timing(runtime, self.adapter.capabilities.timing)
        self.runtime = StationRuntime(
            runtime,
            clock,
            LoopScheduler(clock),
            self.port,
            random.Random(secrets.randbits(128)),
            HalfHistory(clock.monotonic_ms, clock.utc_s, store, first_run=False),
        )
        self.port.runtime = self.runtime
        self.adapter.link_of = self.runtime.link_frame
        self.levels = Levels(store, faults.logger, self._send_test)
        self._callsign = config.callsign
        self.device: SoundDevice | None = None
        self.on_ready: Callable[[], object] | None = None  # hears that the card is open
        self._lost: asyncio.Event = asyncio.Event()

    async def _send_test(self) -> bool:
        return await self.port.send_test(burst_for_test(self._callsign, self.adapter.block_max))

    def can_move(self, key: int) -> bool:
        """Whether this station may ask the peer of session ``key`` to move with it: it
        opened the session, and both stations have QSY on (spec 12.2)."""
        session = self.runtime.sessions.get(key)
        return (
            session is not None
            and session.qsy_machine is not None
            and not session.responder
            and session.state.phase is Phase.CONNECTED
        )

    def move(self, key: int, candidates: tuple[QsyCandidate, ...]) -> str:
        """The operator moves session ``key`` to one of ``candidates``; "ok" or why not."""
        if self.runtime.moving:
            return "moving"
        if not self.can_move(key):
            return "cannot_move"
        self.runtime.move(key, candidates)
        return "ok"

    # ---------------------------------------------------------------- the card

    async def _open(self) -> None:
        mixers = await asyncio.to_thread(self.find_mixers, *self._refs)
        playback, capture = await asyncio.to_thread(self.find_card, *self._refs)
        self._lost.clear()
        device = SoundDevice(self.clock, playback, capture, self._card_lost)
        device.listener = self.adapter
        self.device = device
        await self.levels.opened(device, mixers)  # before anything can be played
        self.adapter.device = device
        await self.adapter.open(profile.PROFILE)
        try:
            device.open()
        except AlsaError as e:
            raise CardError(f"the sound card does not start: {e}") from e
        self.unavailable = None
        self.faults.clear(FAULT)
        if self.on_ready is not None:
            self.on_ready()

    def _card_lost(self, reason: str) -> None:
        self._fault(reason)
        self._lost.set()

    def _fault(self, reason: str) -> None:
        if FAULT in self.faults.active and reason != self.unavailable:
            self.faults.logger.warning("modem still unavailable: %s", reason)
        self.unavailable = reason
        self.faults.fault(FAULT, reason)

    async def _close_card(self) -> None:
        device, self.device = self.device, None
        self.levels.closed()
        self.adapter.device = NoDevice()
        if device is not None:
            await device.close()

    async def run(self) -> None:
        """Keeps the card open, until cancelled."""
        pause = self.first_pause_s
        try:
            while True:
                try:
                    await self._open()
                except CardError as e:
                    self._fault(str(e))
                except Exception as e:  # nothing may end the modem without a word
                    self._fault(f"the modem does not start: {e!r}")
                else:
                    opened = self.clock.monotonic_ms()
                    following = asyncio.create_task(self.levels.follow())
                    try:
                        await self._lost.wait()
                    finally:
                        following.cancel()
                    await self._close_card()
                    if self.clock.monotonic_ms() - opened > MAX_PAUSE_S * 1_000:
                        pause = self.first_pause_s  # it worked: the pauses start over
                await asyncio.sleep(pause)
                pause = min(pause * 2, MAX_PAUSE_S)
        finally:
            await self.adapter.close()
            await self._close_card()


__all__ = ["DEVICE_MS", "FAULT", "Codec2Error", "ModemPort", "StationModem", "open_card"]


def _is_device(device: SoundDevice | NoDevice) -> AudioDevice:
    return device  # mypy proves both are what the adapter plays on
