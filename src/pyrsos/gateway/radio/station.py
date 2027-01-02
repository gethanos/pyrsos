# SPDX-License-Identifier: AGPL-3.0-or-later
"""The station's radio side: the same for the gateway and the setup wizard's PTT
test (T5.8; decision 0089).

``StationRadio`` puts together what transmits: the radio's port owned by the
gateway and relayed to ``rigctld`` (``OwnedRadio``, decision 0087), its PTT
(``RadioPtt``, decision 0088) and the transmit controller over it. Its ``run``
is the connection manager (Guide 4.1):

- **Health.** At an interval it reads the radio's frequency, on the one
  ``rigctld`` connection the PTT uses, and only while the controller is idle: a
  health read never runs into a transmission or a PTT readback, and it is never
  a PTT read, so it cannot feed a cache the readback must not trust.
- **Loss.** A failed read, or the port lost under the relay, makes the radio
  unhealthy at once: the controller drops PTT by its fault path and inhibits
  transmission. A lost port is reported the moment the relay sees it, not at
  the next read.
- **Recovery.** The radio is then closed, port and ``rigctld`` both, and opened
  again by the station file's path, which on Linux is the ``by-id`` name that
  follows the device to its new number. It is reopened only to recover, never
  on a schedule, after a pause that doubles up to a limit. A reopened radio
  that answers is healthy again, but transmission stays inhibited until the
  controller's readback finds PTT released (``recovered``). Only an inhibit
  that the radio's health explains is lifted this way: a radio fault, a radio that is
  not connected or did not answer at start-up, or a PTT that could not be read, which the
  readback then verifies, and a tune past the key-down limit, which the radio
  ends on its own. One with another cause, an emergency stop or a PTT read
  back keyed, needs the operator.
- **Not connected** (decision 0180). A radio whose port is not there when the gateway
  starts is no reason to end: ``open`` raises ``RadioAbsent`` with the controller and the
  PTT made and nothing opened, and ``run`` opens the radio once it is there, as after a
  loss. Until then transmission is inhibited as ``radio_absent``.
- **The dial** (decision 0119), on a station with a modem. The operator owns the radio
  and chooses the frequency Pyrsos works on (``use_frequency``), any frequency: where he
  turned the dial, or one he picked, to which the dial is then set. While the dial is
  elsewhere, or none was chosen, Pyrsos is **paused**: a state of its
  own, no fault and no inhibit, in which the station's bursts are held back. It goes
  on by itself once the dial is back, and never follows the dial by itself; only a
  session's move changes it.
  Each read of the dial counts: the health reads', the controller's own before it
  keys, and a tune's.
- **Moves** (decision 0133). A session's QSY moves the dial (``move``) and brings it
  back. While it is away, ``session_hz`` says where, and Pyrsos works there; the
  frequency the operator chose stays the one it calls on. A move, or the return, that
  finds the dial or the mode changed by hand leaves the radio as it is and fails. After
  a failed return Pyrsos is paused until the dial is where the station calls, or the
  operator chooses. The dial may be read on its way during a move, which is no pause.
  A tune, a test of the levels and a choice by the operator wait for the end of the
  transaction or say that the radio is busy.
- **Tunes.** ``tune`` starts the radio's own tuner on the operator's request,
  under a grant like any transmission (spec 13.2, 13.3; decision 0090): on the
  frequency the operator names, the key-down limit reserved in the duty cycle.
  The radio ends its tune; PTT read back released completes it. Each tune is
  reported as ``radio.tune_started``, then ``radio.tune_completed`` or
  ``radio.tune_failed``. From the request to its end the station's own traffic is
  held (decision 0130), so a tune during a session waits for the burst under way
  and the session goes on after it. A tune and the setting of the radio never overlap:
  a tune waits until the dial and the mode are set, and a choice of a frequency is refused
  as ``radio_busy`` from the request of a tune to its end. A station with a modem is
  tuned where it works then: another frequency, such as the one it has just left, is
  refused as ``other_frequency``, and neither the dial nor the tuner is touched.
- **Pause.** ``pause`` holds the station's own traffic until the operator lets it
  continue (decision 0130).
- **Faults** go to the gateway's fault log, which logs and publishes them
  (``radio.fault``, ``radio.recovered``). A radio fault clears only when the
  radio answers and transmission is no longer inhibited: an answer alone says
  nothing of PTT, and a readback that finds PTT keyed leaves the fault reported
  for the operator.

``opening_refused`` is decision 0085's rule for whatever opens the radio's port, the
gateway before each opening and the PTT test: a model with hardware handshake keeps RTS
high while its port is open, so its port is opened only when the USB
identity names the radio itself or the station file states that the interface
does not key the transmitter on RTS; never when the file states that it does.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from typing import Any

from pyrsos.codec.clock import Clock
from pyrsos.gateway.config import GatewayConfig, RadioConfig
from pyrsos.gateway.logs import FaultLog
from pyrsos.gateway.radio.discovery import Discovery
from pyrsos.gateway.radio.hamlib import SerialCaps
from pyrsos.gateway.radio.port import Lines, PortError
from pyrsos.gateway.radio.ptt import RadioPtt
from pyrsos.gateway.radio.rigctld import (
    OwnedRadio,
    RadioAbsent,
    RadioSettings,
    RigctldClient,
    RigctldError,
)
from pyrsos.gateway.txcontrol import (
    HELD,
    DutyCycle,
    Grant,
    LoopScheduler,
    TxController,
    TxDenied,
    TxPolicy,
    TxRequest,
)

FAULT = "radio"
# Inhibits the radio's health explains, which the connection manager may lift
# once the radio answers again and PTT reads back released.
# A tune past the key-down limit is lifted the same way: the radio ends it.
HEALTH_INHIBITS = frozenset(
    {"radio_absent", "radio_fault", "radio_check", "ptt_unverified", "tune_overrun"}
)
STATION_CHANNEL = 1  # the channel profile the station's own bursts are authorized under
LISTEN_MS = 300  # a channel this long quiet before the station keys (spec 13.3)
TUNE_CARRIER = -2  # the channel profile a tune is authorized under (the PTT test's is -1)
# A tune's carrier, around the dial: its exact place is the radio's.
TUNE_PASSBAND_HZ = (-3_000, 3_000)
DATA_MODE = "PKTUSB"  # Hamlib's name for upper sideband with sound from the data input
MODE_READS, MODE_READ_S = (
    6,
    0.25,
)  # for a mode or a frequency: a radio's backend may answer from its cache for a while
ASSESS_WAIT_MS = 3_000  # the modem listens for a second after a change of frequency
TUNE_WAIT_MS = 10_000  # for a busy channel to become quiet, such as after the peer's burst
WAITS_FOR = frozenset({"channel_busy", "listen", "channel_unknown"})
WAIT_S = 0.1  # between two looks at the radio or the channel


def authorizes_nothing() -> TxPolicy:
    """The policy of a radio side that keys nothing: a gateway without a modem, or
    the PTT test until the operator confirms (decision 0089)."""
    return TxPolicy(frozenset(), {}, DutyCycle(1, 1.0))


def station_policy(config: GatewayConfig, can_tune: bool = False) -> TxPolicy:
    """The gateway's policy from its station file: the key-down limit and duty
    cycle of ``[limits]``; with ``can_tune``, a radio whose tuner Hamlib can start, a tune
    on any frequency, since the operator names it (decisions 0090, 0119, 0134);
    with a modem, the station's bursts, on no frequency until the operator has chosen one
    (decision 0119). Nothing else is authorized."""
    limits = config.limits
    duty = DutyCycle(limits.max_key_down_s * 1000, limits.duty_fraction)
    bands: dict[int, tuple[tuple[int, int], ...] | None] = {}
    if can_tune and config.tuner.kind != "none":
        bands[TUNE_CARRIER] = None
    if config.modem.kind != "none":
        bands[STATION_CHANNEL] = ()
    listen_ms = 0 if config.modem.kind == "none" else LISTEN_MS
    return TxPolicy(frozenset(bands), bands, duty, listen_ms)


def data_modes(radio_mode: str, caps: SerialCaps) -> tuple[str, ...]:
    """The modes to try for the modem, by Hamlib's names, best first; none: the
    radio's mode is left as it is (decision 0132)."""
    if radio_mode == "keep":
        return ()
    if radio_mode != "auto":
        return (radio_mode,)
    return (DATA_MODE, "USB") if DATA_MODE in caps.modes else ("USB",)


def settings(radio: RadioConfig, caps: SerialCaps) -> RadioSettings:
    """How the station file's radio is opened, with what Hamlib says of its model."""
    if radio.hamlib_model is None or radio.serial is None:
        raise ValueError("a rigctld radio has a Hamlib model and a serial port")
    return RadioSettings(
        radio.hamlib_model,
        radio.serial.id,
        radio.ptt,
        radio.serial_speed if radio.serial_speed is not None else caps.rate_max,
        caps.hardware_handshake,
        caps.serial,
        radio.serial.name,
    )


def names_radio(radio: RadioConfig, found: Discovery) -> bool:
    """The USB identity of the station file's port names the radio itself: the
    radio found on it suggests the file's profile, by an identity that only the
    radio has (decision 0085)."""
    p = radio.profile
    if p is None or p.usb is None or not p.usb.names_radio or radio.serial is None:
        return False
    port = radio.serial.id
    return any(p.id in c.models and any(s.id == port for s in c.serial) for c in found.radios)


def opening_refused(
    radio: RadioConfig, caps: SerialCaps, find: Callable[[], Discovery]
) -> str | None:
    """Why the radio's port must not be opened, or None (decision 0085, point 12). ``find``
    looks at what is connected, where that decides."""
    if not caps.hardware_handshake:
        return None
    if radio.rts_keys_transmitter is True:
        return (
            "the station file states that RTS keys the transmitter on this interface, and"
            " this model holds RTS high while its port is open: the port is not opened"
        )
    if radio.rts_keys_transmitter is False or names_radio(radio, find()):
        return None
    return (
        "this model holds RTS high while its port is open, and the USB identity does not"
        " name the radio, so the port may belong to an interface that keys the transmitter"
        " on RTS: the port is not opened until the station file states"
        " radio.rts_keys_transmitter = false (run the setup wizard, or check the interface"
        " and write it)"
    )


class StationRadio:
    """The radio's port, PTT and transmit controller, and the connection manager."""

    def __init__(
        self,
        settings: RadioSettings,
        clock: Clock,
        policy: TxPolicy,
        faults: FaultLog | None = None,
        interval_s: float = 2.0,
        first_pause_s: float = 1.0,
        max_pause_s: float = 30.0,
        lines: Lines | None = None,
        modem: bool = False,
        data_modes: tuple[str, ...] = (),
        refused: Callable[[], str | None] = lambda: None,
        **ptt_timing: float,
    ) -> None:
        self.modem = modem
        self.data_modes = data_modes  # to try for the modem, best first
        self.works_on_hz: int | None = None  # the frequency the operator chose
        self.works_in: str | None = None  # the radio's mode then; None: it cannot say
        # hears where the station may work: that frequency, or None while paused
        self.on_working: Callable[[int | None], None] | None = None
        self._working_hz: int | None = None  # as last told
        # hears, while the station is paused, that the dial or the mode changed again
        self.on_elsewhere: Callable[[], None] | None = None
        self._elsewhere: tuple[int | None, str | None] | None = None  # as last seen
        self.session_hz: int | None = None  # where a session has moved the station
        self._on_the_way = False  # a move is setting the dial
        self._left_at: int | None = None  # where a move that failed left the dial
        self.transaction: Callable[[], bool] = lambda: False  # a QSY is under way
        self.settings = settings
        self.clock = clock
        self.policy = policy
        self.faults = faults
        self._told_held = False  # said once that the radio answers while a stop is held
        self.interval_s = interval_s
        self.first_pause_s = first_pause_s
        self.max_pause_s = max_pause_s
        self.lines = lines
        self.refused = refused  # why the port must not be opened now, or None
        self.ptt_timing = ptt_timing  # the readback's periods, shorter only in tests
        self.owned: OwnedRadio | None = None
        self.ptt: RadioPtt | None = None
        self.controller: TxController | None = None
        self.reopens = 0  # times the radio was opened again to recover
        # hears ("radio.tune_started" and the rest, what it says) for each tune
        self.on_tune: Callable[[str, dict[str, Any]], object] | None = None
        self._tunes: set[asyncio.Task[bool]] = set()
        self._tune_asked = False  # one tune at a time, from its request to its end
        self.frequency_hz: int | None = None  # what the last health read found
        self.mode: str | None = None  # the same, by Hamlib's name; None: not read
        self._lost = asyncio.Event()
        self._lost_reason = ""

    # ----------------------------------------------------------------- open

    async def open(self) -> RadioPtt:
        """Opens the radio's port and rigctld; raises RigctldError when they cannot or must
        not be opened, RadioAbsent when the port is not there. Then reads the radio's
        health: a radio that does not answer is left open and unhealthy, for the connection
        manager. The first call makes the PTT and the controller, before it opens anything;
        each opening gives the PTT its connection and port."""
        self._lost.clear()
        if self.ptt is None:
            self.ptt = RadioPtt(None, self.settings.ptt, None, **self.ptt_timing)
            scheduler = LoopScheduler(self.clock)
            self.controller = TxController(
                self.clock,
                scheduler,
                self.ptt,
                self.policy,
                spawn=scheduler.spawn,
                modem=self.modem,
            )
            self.controller.on_dial = self._dial_read
        owned = OwnedRadio(self.settings, on_lost=self._port_lost, lines=self.lines)
        if not owned.present():
            raise RadioAbsent(f"the radio is not connected: {self.settings.device} is not there")
        try:
            refused = self.refused()
        except OSError as e:  # a device that comes or goes while they are looked at
            raise RigctldError(f"the connected devices cannot be read: {e}") from None
        if refused is not None:
            raise RigctldError(refused)
        client = await owned.start()  # stops what it started if it fails
        self.owned = owned
        self.ptt.opened(client, owned.port)
        try:
            await self._read_health()
        except RigctldError as e:
            self._unhealthy(str(e))
        return self.ptt

    async def close(self) -> None:
        if self.ptt is not None:
            await self.ptt.close()
        owned, self.owned = self.owned, None
        if owned is not None:
            await owned.stop()  # closing the port lowers its lines (HUPCL)

    # ----------------------------------------------------------------- tune

    @property
    def can_tune(self) -> bool:
        return TUNE_CARRIER in self.policy.authorized

    async def tune(self, frequency_hz: int, anyway: bool = False) -> asyncio.Task[bool]:
        """Starts the radio's tuner on ``frequency_hz`` (spec 13.2), after the burst
        under way and, unless ``anyway``, once the channel is quiet: raises TxDenied
        with the controller's reason when it may not transmit there, or
        ``other_frequency`` when a station with a modem works elsewhere; otherwise
        returns the running tune, True once PTT reads back released."""
        if self.controller is None:
            raise TxDenied("radio_unhealthy")
        if self._tune_asked:
            raise TxDenied("busy")
        self._tune_asked = True
        try:
            await self._until_set(self.controller)
            if self.modem and frequency_hz != self.place_hz:
                raise TxDenied("other_frequency")
        except BaseException:
            self._tune_asked = False
            raise
        limit_ms = self.policy.duty.max_keydown_ms
        request = TxRequest(
            TUNE_CARRIER, frequency_hz, TUNE_PASSBAND_HZ, limit_ms, by_hand=True, anyway=anyway
        )
        self.controller.holds.add("tune")
        try:
            grant = await self._tune_grant(self.controller, request)
        except BaseException:
            self._tune_over(self.controller)
            raise
        task = asyncio.get_running_loop().create_task(self._tuning(grant, frequency_hz))
        self._tunes.add(task)
        task.add_done_callback(self._tunes.discard)
        return task

    async def _tune_grant(self, controller: TxController, request: TxRequest) -> Grant:
        await self._until_idle(controller)
        until_ms = self.clock.monotonic_ms() + TUNE_WAIT_MS
        while True:
            try:
                return await controller.request(request)
            except TxDenied as e:
                if e.reason not in WAITS_FOR or self.clock.monotonic_ms() >= until_ms:
                    raise
            await asyncio.sleep(WAIT_S)

    async def _until_idle(self, controller: TxController) -> None:
        """Until the transmission under way is over and PTT was read back."""
        while not controller.idle:
            await asyncio.sleep(WAIT_S)

    async def _until_set(self, controller: TxController) -> None:
        """Until the radio's dial and mode are set, and no QSY is under way: a held station
        would miss its times."""
        while self.transaction() or "mode" in controller.holds:
            await asyncio.sleep(WAIT_S)

    def _tune_over(self, controller: TxController) -> None:
        self._tune_asked = False
        controller.holds.discard("tune")

    async def _tuning(self, grant: Grant, frequency_hz: int) -> bool:
        """The tune, and the station's own traffic again after it. What the modem
        heard during the carrier says nothing about the channel, so it is told anew
        where it works."""
        try:
            return await self._run_tune(grant, frequency_hz)
        finally:
            self._tune_over(grant.controller)
            self._tell_working(again=True)

    async def _run_tune(self, grant: Grant, frequency_hz: int) -> bool:
        self._tell("radio.tune_started", {"frequency_hz": frequency_hz})
        self._dial_read(frequency_hz)  # what is heard from now on is heard there
        try:
            done = await grant.tune()
        except TxDenied as e:
            failed: dict[str, Any] = {"frequency_hz": frequency_hz, "reason": e.reason}
            if e.__cause__ is not None:
                failed["detail"] = str(e.__cause__)  # what the radio or rigctld said
            self._tell("radio.tune_failed", failed)
            return False
        if done:
            assert grant.keyed_at is not None and grant.ended_at is not None
            seconds = round((grant.ended_at - grant.keyed_at) / 1000, 1)
            completed: dict[str, Any] = {"frequency_hz": frequency_hz, "seconds": seconds}
            if self.ptt is not None and self.ptt.tune_note is not None:
                completed["detail"] = self.ptt.tune_note  # a frequency refused, then taken
            self._tell("radio.tune_completed", completed)
        else:
            assert self.controller is not None
            reason = self.controller.inhibited or "ended"
            self._tell("radio.tune_failed", {"frequency_hz": frequency_hz, "reason": reason})
        return done

    # ---------------------------------------------------------------- pause

    @property
    def paused_by_operator(self) -> bool:
        return self.controller is not None and "pause" in self.controller.holds

    async def pause(self) -> None:
        """The station sends nothing by itself until ``go_on``. Returns once the
        transmission under way is over and PTT was read back."""
        if self.controller is None:
            return
        self.controller.holds.add("pause")
        await self._until_idle(self.controller)

    @contextlib.asynccontextmanager
    async def quiet(self, name: str) -> AsyncIterator[None]:
        """The station sends nothing by itself in here, and at the start no transmission
        is under way and the modem has heard the channel, if it does so in time: the
        operator's own turn. Raises TxDenied while another has it."""
        if self.controller is None:
            raise TxDenied("radio_unhealthy")
        if name in self.controller.holds or self.transaction():
            raise TxDenied("busy")
        self.controller.holds.add(name)
        try:
            await self._until_idle(self.controller)
            until_ms = self.clock.monotonic_ms() + ASSESS_WAIT_MS
            while self.controller.channel[0] is None and self.clock.monotonic_ms() < until_ms:
                await asyncio.sleep(WAIT_S)
            yield
        finally:
            self.controller.holds.discard(name)

    def go_on(self) -> None:
        if self.controller is not None:
            self.controller.holds.discard("pause")

    def _tell(self, what: str, data: dict[str, Any]) -> None:
        if self.on_tune is not None:
            self.on_tune(what, data)

    # --------------------------------------------------------------- health

    async def _read_health(self) -> None:
        """One health read: the frequency, with a modem the mode too, never PTT.
        Raises RigctldError."""
        assert self.ptt is not None
        client = await self.ptt.connection()
        answer = await client.command("get_freq")
        try:
            frequency_hz = round(float(answer["Frequency"]))
        except (KeyError, ValueError):
            raise RigctldError(f"the radio's frequency cannot be read from {answer}") from None
        mode = await self._read_mode(client) if self.modem else None
        self.ptt.healthy = True
        self.mode = mode
        self._dial_read(frequency_hz)

    async def _read_mode(self, client: RigctldClient) -> str | None:
        """The radio's mode, or None from a radio that cannot say. Raises RigctldError
        when it does not answer."""
        try:
            return (await client.command("get_mode")).get("Mode") or None
        except RigctldError as e:
            if e.code is None:  # no answer: the connection is gone
                raise
            return None

    # ------------------------------------------------------------- the dial

    @property
    def paused(self) -> bool:
        """The radio is not where the operator had Pyrsos work, or he has not yet
        chosen: the dial is on another frequency, or the radio in another mode."""
        return self.modem and (
            self.works_on_hz is None or self.frequency_hz != self.place_hz or self.other_mode
        )

    @property
    def place_hz(self) -> int | None:
        """Where Pyrsos works now: on a session's frequency, or where the operator chose."""
        return self.works_on_hz if self.session_hz is None else self.session_hz

    @property
    def other_mode(self) -> bool:
        return None not in (self.works_in, self.mode) and self.mode != self.works_in

    def _dial_read(self, frequency_hz: int) -> None:
        self.frequency_hz = frequency_hz
        self._tell_working()

    def work_on(self, frequency_hz: int | None, mode: str | None = None) -> None:
        """The frequency the operator chose and the radio's mode there, now or before the
        gateway was started again; None: none was ever chosen, or no mode was read."""
        self.works_on_hz, self.works_in = frequency_hz, mode
        self.session_hz = self._left_at = None
        self._tell_working(again=True)

    def _tell_working(self, again: bool = False) -> None:
        """Tells a change; ``again``: also that the station still works there."""
        if self._on_the_way:
            return
        working_hz = None if self.paused else self.place_hz
        was = self._elsewhere
        self._elsewhere = (self.frequency_hz, self.mode) if self.paused else None
        if working_hz != self._working_hz or (again and working_hz is not None):
            self._working_hz = working_hz
            if self.on_working is not None:
                self.on_working(working_hz)
        elif self._elsewhere not in (was, None) and self.on_elsewhere is not None:
            self.on_elsewhere()

    async def use_frequency(self, dial_hz: int | None = None) -> str:
        """The operator's choice: Pyrsos works on ``dial_hz``, to which the radio's dial
        is set, or without it where the dial is now, whatever that frequency is. The
        radio's mode for the modem is set as well, and what it reads back is the mode
        Pyrsos works in: a radio that does not take the mode is left in its own, which
        the operator is told. Returns "ok", or why not: a radio that did not take the
        frequency stays where its dial reads, and Pyrsos where it worked."""
        result = await self._set_radio(dial_hz)
        if result == "ok":
            self.work_on(self.frequency_hz, self.mode)
        return result

    async def go_back(self) -> str:
        """The operator has the radio brought back to where Pyrsos works, after its dial or
        its mode was changed: an open session goes on there. Returns as ``use_frequency``."""
        if self.place_hz is None:
            return "no_frequency"
        return await self._set_radio(self.place_hz)

    async def _set_radio(self, dial_hz: int | None) -> str:
        """Sets the dial, unless it is to stay, and the mode for the modem."""
        if self.controller is None or self.ptt is None or not self.ptt.healthy:
            return "radio_unhealthy"
        busy = self._tune_asked or "mode" in self.controller.holds or self._on_the_way
        if busy or not self.controller.idle:
            return "radio_busy"
        self.controller.holds.add("mode")  # nothing is keyed while the mode changes
        try:
            client = await self.ptt.connection()
            if dial_hz is not None and not await self._set_dial(client, dial_hz):
                return "frequency_refused"
            await self._set_mode(client)
            await self._read_health()  # after it: a mode can bring its own dial offset
            moved = dial_hz is not None and self.frequency_hz != dial_hz
            if dial_hz is not None and moved and not await self._set_dial(client, dial_hz):
                return "frequency_refused"
        except RigctldError:
            return "radio_unhealthy"
        finally:
            self.controller.holds.discard("mode")
        return "ok"

    async def move(self, dial_hz: int) -> bool:
        """Moves the dial for a session's QSY, or back (spec 12). False when the radio
        is not there with the mode Pyrsos works in: it did not take the frequency or
        does not answer, or it was not where Pyrsos had it, which only the operator
        changes back. After a return the station belongs where it calls, wherever the
        dial is."""
        controller = self.controller
        chosen_hz = self.works_on_hz
        returning = dial_hz == chosen_hz
        try:
            if controller is None or self.ptt is None or not self.ptt.healthy:
                return False
            while not controller.idle or "mode" in controller.holds:
                await asyncio.sleep(WAIT_S)
            if self.works_on_hz != chosen_hz:  # the operator chose another meanwhile
                return False
            self._on_the_way = True
            return await self._go_to(dial_hz)
        except RigctldError:
            return False
        finally:
            self._on_the_way = False
            if returning:
                self.session_hz = None
            self._tell_working()

    async def _go_to(self, dial_hz: int) -> bool:
        assert self.ptt is not None
        client = await self.ptt.connection()
        await self._read_health()
        there = self.frequency_hz == dial_hz and not self.other_mode
        if self.paused and not there and self.frequency_hz != self._left_at:
            return False  # the operator turned the dial, or chose another mode
        if not await self._set_dial(client, dial_hz):
            self._left_at = self.frequency_hz
            return False
        if self.other_mode:  # some radios keep a mode for each band
            await self._set_mode(client)
            if not await self._set_dial(client, dial_hz):
                self._left_at = self.frequency_hz
                return False
        self.session_hz, self._left_at = dial_hz, None
        return not self.paused

    async def _set_dial(self, client: RigctldClient, dial_hz: int) -> bool:
        """Sets the dial; True when it reads back there. What the radio answers to the
        command does not count: some refuse it and take the frequency (decision 0090)."""
        try:
            await client.command("set_freq", str(dial_hz))
        except RigctldError as e:
            if e.code is None:
                raise
        for wait_s in (*(MODE_READ_S,) * MODE_READS, 0):
            await self._read_health()
            if self.frequency_hz == dial_hz:
                return True
            await asyncio.sleep(wait_s)
        return False

    async def _set_mode(self, client: RigctldClient) -> None:
        """The first mode for the modem that the radio takes and reads back. One that
        reads back as another mode for the modem was taken as well: some radios report
        their data mode as USB, and setting USB then would end it. As for the dial, what
        reads back counts and not the answer to the command."""
        if not self.data_modes or await self._read_mode(client) == self.data_modes[0]:
            return
        for mode in self.data_modes:
            try:
                refused = False
                await client.command("set_mode", mode, "0")  # 0: the mode's usual filter
            except RigctldError as e:
                if e.code is None:
                    raise
                refused = True
            read = await self._read_mode(client)
            for _ in range(MODE_READS):
                if read in (mode, None):
                    break
                await asyncio.sleep(MODE_READ_S)
                read = await self._read_mode(client)
            if read in self.data_modes or (read is None and not refused):
                return

    @property
    def mode_fits(self) -> bool:
        """The radio is in a mode for the modem, as far as it can say."""
        return not self.data_modes or self.mode is None or self.mode in self.data_modes

    def _unhealthy(self, reason: str, absent: bool = False) -> None:
        self._told_held = False
        if self.ptt is not None:
            self.ptt.healthy = False
        if self.faults is not None:
            self.faults.fault(FAULT, reason)
        if self.controller is not None:
            # PTT dropped by the direct path, inhibited
            if absent:
                self.controller.inhibit("radio_absent")
            else:
                self.controller.radio_fault()

    def _port_lost(self, reason: str) -> None:
        """The relay lost the radio's port: unhealthy now, then recovery."""
        self._lost_reason = reason
        self._lost.set()
        self._unhealthy(reason)

    async def _watch(self) -> None:
        """Health reads until the radio fails; raises with the reason."""
        assert self.controller is not None
        while True:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._lost.wait(), self.interval_s)
            if self._lost.is_set():
                raise PortError(self._lost_reason)
            if not self.controller.idle:
                continue  # never during a transmission or a readback
            await self._read_health()
            if self.controller.inhibited in HEALTH_INHIBITS and self.controller.idle:
                await self.controller.recovered()  # lifted only if PTT reads back released
            held = self.controller.inhibited
            if self.faults is None:
                continue
            if held is None:
                self.faults.clear(FAULT)  # answering, and PTT verified released
            elif held in HELD and FAULT in self.faults.active and not self._told_held:
                # The fault stays until PTT is verified, which for an inhibit held
                # for the operator is the operator's recovery (decision 0096): said
                # once, so the log shows the radio is back.
                self._told_held = True
                self.faults.logger.info(
                    "the radio answers again; transmission stays inhibited (%s)"
                    " until an operator recovers it",
                    held,
                )

    async def run(self) -> None:
        """The connection manager, until cancelled; the radio is closed on the way
        out. ``open`` must have been called once, whether the radio was there or not."""
        pause = self.first_pause_s
        try:
            while True:
                try:
                    if self.owned is None:
                        self.reopens += 1
                        await self.open()
                    if self.ptt is not None and self.ptt.healthy:
                        pause = self.first_pause_s  # a radio that answers starts the pauses over
                    await self._watch()
                except RadioAbsent as e:
                    self._unhealthy(str(e), absent=True)
                except (RigctldError, PortError) as e:
                    if not self._lost.is_set():  # a lost port was reported already
                        self._unhealthy(str(e))
                await self.close()
                await asyncio.sleep(pause)
                pause = min(pause * 2, self.max_pause_s)
        finally:
            await self.close()


__all__ = [
    "FAULT",
    "HEALTH_INHIBITS",
    "STATION_CHANNEL",
    "StationRadio",
    "TUNE_CARRIER",
    "TUNE_PASSBAND_HZ",
    "data_modes",
    "authorizes_nothing",
    "names_radio",
    "opening_refused",
    "settings",
    "station_policy",
]
