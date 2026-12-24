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
"""

from __future__ import annotations

import asyncio
import random
import secrets
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from pyrsos.adapters.datac import profile
from pyrsos.adapters.datac.adapter import DatacAdapter
from pyrsos.adapters.datac.codec2 import Codec2, Codec2Error
from pyrsos.adapters.sound import AudioDevice
from pyrsos.codec.clock import Clock
from pyrsos.codec.registry import Capability
from pyrsos.codec.tlv import Tlv
from pyrsos.gateway.config import GatewayConfig
from pyrsos.gateway.devices import DeviceRef
from pyrsos.gateway.im import PYRSOS_IM, ImService
from pyrsos.gateway.link import fitted
from pyrsos.gateway.logs import FaultLog
from pyrsos.gateway.radio.station import STATION_CHANNEL
from pyrsos.gateway.sound.alsa import AlsaError, Pcm, UnusableDevice
from pyrsos.gateway.sound.cards import CardError, held_message, pcm_name
from pyrsos.gateway.sound.device import UNCERTAINTY_MS, SoundDevice, Stream
from pyrsos.gateway.stationport import StationPort
from pyrsos.gateway.txcontrol import LoopScheduler, TxController
from pyrsos.link_api import TxJob
from pyrsos.state import AppSupport, StationConfig
from pyrsos.transport.halves import HalfHistory, HalfStore
from pyrsos.transport.runtime import RuntimeConfig, StationRuntime

FAULT = "modem"
DEVICE_MS = 300  # for the sound to reach the radio and its end to be sure; T7.10
FIRST_PAUSE_S, MAX_PAUSE_S = 1.0, 30.0
MAX_RECORD, CREDIT = 20_000, 64
PASSBAND_HZ = (  # of every mode, above the dial
    min(m.audio_hz[0] for m in profile.MODES.values()),
    max(m.audio_hz[1] for m in profile.MODES.values()),
)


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

    def __post_init__(self) -> None:
        super().__post_init__()
        self.adapter.permit(frozenset(profile.MODES))

    def passband_hz(self, job: TxJob) -> tuple[int, int]:
        return self.adapter.audio_hz(job)

    def reserved_ms(self, job: TxJob) -> int:
        return self.adapter.airtime_ms(job) + DEVICE_MS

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


class StationModem:
    def __init__(
        self,
        config: GatewayConfig,
        clock: Clock,
        controller: TxController,
        faults: FaultLog,
        store: HalfStore,
        find_card: Callable[[DeviceRef, DeviceRef], Streams] = open_card,
        first_pause_s: float = FIRST_PAUSE_S,
    ) -> None:
        """Raises Codec2Error when the codec2 library cannot be used."""
        Codec2()  # a library that is missing does not come back by itself
        audio = config.audio
        if audio.output is None or audio.input is None:
            raise ValueError("a modem needs both directions of [audio]")
        self._refs = audio.output, audio.input
        self.clock = clock
        self.faults = faults
        self.find_card = find_card
        self.first_pause_s = first_pause_s
        self.unavailable: str | None = "the sound card has not been opened yet"
        loop = asyncio.get_running_loop()

        def defer(call: Callable[[], None]) -> None:
            loop.call_soon(call)

        self.adapter = DatacAdapter(clock, NoDevice(), defer)
        self.port = ModemPort(self.adapter, controller, channel_profile=STATION_CHANNEL)
        station = StationConfig(
            config.callsign,
            self.adapter.capabilities.profiles,
            Capability.DATAGRAM,
            MAX_RECORD,
            CREDIT,
        )
        parameters = tuple(Tlv(*p) for p in ImService.channel_params(config.im_max_text))
        im = AppSupport(PYRSOS_IM, parameters)
        self.runtime = StationRuntime(
            fitted(
                RuntimeConfig(station, (im,), auto_accept=config.modem.accept_calls),
                self.adapter.capabilities,
            ),
            clock,
            LoopScheduler(clock),
            self.port,
            random.Random(secrets.randbits(128)),
            HalfHistory(clock.monotonic_ms, clock.utc_s, store, first_run=False),
        )
        self.port.runtime = self.runtime
        self.adapter.link_of = self.runtime.link_frame
        self.device: SoundDevice | None = None
        self._lost: asyncio.Event = asyncio.Event()

    # ---------------------------------------------------------------- the card

    async def _open(self) -> None:
        playback, capture = await asyncio.to_thread(self.find_card, *self._refs)
        self._lost.clear()
        device = SoundDevice(self.clock, playback, capture, self._card_lost)
        device.listener = self.adapter
        self.device = device
        self.adapter.device = device
        await self.adapter.open(profile.PROFILE)
        try:
            device.open()
        except AlsaError as e:
            raise CardError(f"the sound card does not start: {e}") from e
        self.unavailable = None
        self.faults.clear(FAULT)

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
                    await self._lost.wait()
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
