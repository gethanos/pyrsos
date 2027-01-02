# SPDX-License-Identifier: AGPL-3.0-or-later
"""The transmit controller, with watchdog and duty cycle (spec 13.3; T2.6, T5.8).

The one path to PTT (Guide 6.6), the same for a simulated and a real radio:
only the radio under it changes. ``request`` checks, in order: emergency stop
and inhibit, radio health, another transmission or radio operation still in
progress, operator authorization of the channel profile, band edges of the
occupied passband, the listen period, the key-down limit and the duty cycle;
any failure raises ``TxDenied`` and keys nothing.

**A grant's life** (``Phase``): ``READY`` when given; ``CHECKING`` while the
radio's dial is read before it is keyed; ``KEYING`` while its key command is out,
with the watchdog already armed for the planned airtime or the key-down limit,
whichever is shorter; ``KEYED``; ``UNKEYING`` while its unkey command is out, at
its own end; ``VERIFYING`` while PTT is read back from the
radio, after its own end or an early one; ``ENDED`` once that is over. Its
key-down time counts for the duty cycle from keying to unkeying. The grant holds
the radio from ``CHECKING`` until it ends, so nothing else keys meanwhile.

**Before the radio is keyed** (decision 0119). A request is checked at once, but asking
a real radio anything takes time, and what was checked may change meanwhile. So in
``CHECKING``, where nothing transmits, the dial is read and told to whoever follows it
(``on_dial``). A dial that is not where the request was checked ends the grant as
``dial_moved``, with nothing keyed: the operator owns the radio, so a turned dial is no
fault and inhibits nothing, but nothing goes out on a frequency the station does not
work on. Whoever follows the dial then holds the station's bursts back until it is there
again. A dial that cannot be read is a failed radio operation. Then every check is made
again, the channel's included, and only then does the key command go out. A channel that
was busy before the key command went out, but is only reported so while it is out, ends
the grant early as soon as the command has returned: the radio was keyed for a moment,
without sound. What the busy detector says of the time after the key command does not
count, because a radio that goes over to transmit changes what is heard. Whoever enters
the grant is told why nothing may be sent, and plays nothing.

**Holds** (decision 0130). A hold, such as the operator's pause or a tune that waits for
its turn, refuses every request but the operator's own (``TxRequest.by_hand``) as
``held``. It is looked at with every other check, so again in ``CHECKING`` before the
key command goes out. A grant from ``KEYING`` on is not touched and comes to its own
end; whoever set the hold waits for ``idle``. A hold is no fault: it inhibits nothing,
and it is over as soon as it is lifted.

**Although busy** (decision 0130). A request the operator started by hand may name that
he sends it although the channel is busy (``TxRequest.anyway``). It then passes over
the busy detector's word: a busy channel and the listen period, at the request, in
``CHECKING`` and after the key command. A channel that was never assessed still refuses
it, as does every other check.

**Shutdown.** ``shut_down`` ends a transmission under way early, as below, and
refuses everything from then on. The radio is closed once nothing is in flight.

**An early end** (decision 0119) is any end of a transmission but its own: the
watchdog, an adapter fault, a job the modem fails or breaks off (``cut``), a
radio fault, an emergency stop, a shutdown, a key command that fails or returns
too late, or any other fault while the grant is ``KEYING`` or ``KEYED``. There
is one rule for all of them. In one step PTT is released by the most direct path
the radio offers and the modem is told to stop (``on_cut``): sound left playing
could key a radio on VOX, or go out under the next grant. The grant is marked
``cut``, and its burst counts as not sent, whatever the modem says afterwards.
Then, in ``VERIFYING``, the radio is unkeyed once more by the normal command and
PTT is read back; the grant holds the radio until that is over. A PTT that reads
keyed is ``ptt_stuck``; one that cannot be read inhibits as ``ptt_unverified``,
or keeps the reason of the fault that ended the transmission. Whatever ends the
grant again meanwhile releases PTT again and has it read back once more, so that
no readback begun before a release decides. What inhibits transmission is up to
the cause: the watchdog and an adapter fault do not by themselves, the faults
below do.

**A radio that is not connected** (decision 0180). The controller is made before the radio
is opened. While its port is not there the inhibit is ``radio_absent``, latched by the same
fault path, and the radio is not healthy: no request is granted, so no key command is sent.
The release that path asks for has nothing to act on and fails, which is written down. The
connection manager opens the radio once it is there, its lines low from the first moment,
and the inhibit is lifted as any other that the radio's health explains: by
``recovered()``, when PTT reads back released. A PTT that reads keyed then is
``ptt_stuck``, released again and held for the operator. A held inhibit is not replaced.

**Told** (decision 0134). ``on_ended`` hears once of each transmission whose key command
went out, when its key-down time is over: with None after its own end, or with what ended
it early. It hears of it after PTT was released and the modem stopped, never before. A
tune is told of by the radio side.

**A late key.** A key command that returns after its grant was cut may have keyed
the radio after the release. It is an early end once more, from ``ENDED`` too:
PTT is released and read back again, transmission is inhibited as
``ptt_unverified``, and the grant is refused to whoever was entering it, so no
sound is ever played under it.

**A tune** (spec 13.2, 13.3; decision 0090) is a grant too, checked like any
other, with the key-down limit as its planned airtime, reserved in the duty
cycle before it starts. In ``DIALING`` it holds the radio while the dial is set,
unless it is there already, and read back,
which transmits nothing, so the watchdog is not yet armed; a
fault meanwhile ends it there, and the tuner is never started. A hold does not apply to
it. Once the dial is
set, the inhibit, the adapter and the radio's health are checked again: any of
them now refusing a transmission ends the grant without starting the tuner.
Only then ``KEYING``, with the watchdog armed: its command starts the radio's tuner,
which then transmits on its own; ``KEYED`` while PTT reads back keyed, read
again and again; ``ENDED`` once a readback finds it released, its key-down time
counted to that readback. The controller never unkeys a tune: the radio ends
it. A radio that refuses the command may tune all the same (decision 0159), so the
readbacks decide: one that finds PTT keyed shows the tune, and one that finds it
released before any did ends the grant as ``tune_refused``, with nothing inhibited,
since PTT is known to be released. A tune still keyed when the watchdog fires at the
key-down limit takes the fault path as ``tune_overrun``; the radio may go on tuning, and the inhibit
holds until a readback finds PTT released. That readback finding it keyed keeps
``tune_overrun``, since the radio may still be tuning. An adapter fault refuses
new transmissions but does not touch a tune already started: the modem never
knows a tuner exists, and nothing the controller sends would end the tune.

**Radio operations in flight.** Every key, unkey and readback is counted from
the moment it is sent until it returns, whatever grant it was for: a command
cut off by the watchdog or a fault may still act on the radio. While one is in
flight no grant is given and recovery is refused.

**Faults.** A radio operation that fails or is cancelled, a key command that
returns after its grant ended, a readback that finds PTT still keyed, a radio
fault, an emergency stop, a tune past the key-down limit and a fault found
outside the controller (``inhibit``, such as start-up's PTT check) all take one
path: transmission inhibited first,
then a transmission under way ended early, as above, or any other grant ended
with its key-down time counted, and PTT released by the most
direct path the radio offers (Guide 4, PTT release paths). The inhibit holds
until ``recovered()``, with nothing in flight, finds the radio healthy and PTT
read back released, and no fault has taken the fault path while that readback
ran: a readback begun before a fault says nothing about the radio after it.

**Held for the operator** (decision 0096): ``ptt_stuck`` and ``emergency_stop``
are lifted only by ``recover()``, the operator's recovery, never by
``recovered()``. A fault taking the fault path while one is latched does all the
fault path does but leaves the latched reason: a held inhibit is never turned
into one the gateway lifts by itself. Between the two, ``emergency_stop`` stays
once set. ``recover()``, with no grant, nothing in flight and the radio healthy,
releases PTT again by the most direct path, then reads it back as
``recovered()`` does; released, the inhibit is lifted, whatever its reason; read
keyed, the fault path runs again as ``ptt_stuck``, except after a tune past its
limit, where ``tune_overrun`` stays, as for ``recovered()``: the radio may still
be finishing its tune. The readback counts as in
flight, so nothing keys and no second recovery starts while it runs.

**An inhibit is told.** ``on_inhibit`` hears of every change: the reason and what failed, or
None once it is lifted, whoever lifts it. It hears of it after PTT was released, and what goes
wrong in it changes nothing here.

**A system that is not tested** (decision 0182). On such a system, which macOS is, nothing is
keyed before the operator has confirmed that he knows it: until then ``unconfirmed`` refuses
every request and every tune as ``not_confirmed``, the operator's own too. It is no fault and
no inhibit. It is looked at with every other check, and is not set again once it is lifted.

**A station without a modem.** The adapter's latch holds keying until the
modem says it is ready (spec 13.3). A station with no modem configured has no
adapter to wait for and no channel assessment to make: what it keys, such as
the setup wizard's PTT test, stands on the policy, the radio's health and the
inhibit alone (decision 0089). ``idle`` says that no grant holds the radio and
nothing is in flight, so that a health check of the radio never runs into a
transmission or a readback.

It reads time from the injected clock, schedules the watchdog on an injected
scheduler and runs the work of a synchronous event (the watchdog, a fault)
through an injected ``spawn``. The simulated radio never waits, so in the
simulator ``run_now`` completes that work at once and the simulator runs the
controller exactly; on a real radio ``LoopScheduler`` runs it on the event loop.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any, Protocol

from pyrsos.codec.clock import Clock
from pyrsos.gateway.txcontrol.dutycycle import DutyCycle
from pyrsos.gateway.txcontrol.interface import Ptt, TxDenied, TxRequest
from pyrsos.recent import LINES, Recent

# Inhibits only the operator lifts (decision 0096); the rest the gateway lifts once
# the radio answers and PTT reads back released.
HELD = frozenset({"ptt_stuck", "emergency_stop"})


class Scheduler(Protocol):
    def schedule(self, at_ms: int, action: Callable[[], None]) -> None: ...


Spawn = Callable[[Coroutine[Any, Any, None]], None]


def run_now[T](coro: Coroutine[Any, Any, T]) -> T:
    """Runs a coroutine that never waits, as the simulated adapter's, radio's and
    controller's do; raises if it would have to wait."""
    try:
        coro.send(None)
    except StopIteration as done:
        return done.value  # type: ignore[no-any-return]
    coro.close()
    raise RuntimeError("a simulated coroutine tried to wait")


class LoopScheduler:
    """The scheduler and ``spawn`` of a controller on a real radio: actions run on
    the event loop at the clock's time, and spawned work runs as tasks that are
    kept until they finish."""

    def __init__(self, clock: Clock, loop: asyncio.AbstractEventLoop | None = None) -> None:
        self.clock = clock
        self.loop = loop if loop is not None else asyncio.get_running_loop()
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def now_ms(self) -> int:
        return self.clock.monotonic_ms()

    def schedule(self, at_ms: int, action: Callable[[], None]) -> None:
        delay_s = max(0, at_ms - self.clock.monotonic_ms()) / 1000
        self.loop.call_later(delay_s, action)

    def spawn(self, coro: Coroutine[Any, Any, None]) -> None:
        task = self.loop.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)


@dataclass(frozen=True, slots=True)
class TxPolicy:
    """Operator authorization and limits for one station (spec 13.3)."""

    authorized: frozenset[int]  # channel profiles the operator authorized
    # channel profile -> the ranges it may occupy, absolute Hz: the whole occupied
    # passband falls inside one of them. None: any frequency, since the operator names
    # it with each request.
    bands_hz: Mapping[int, tuple[tuple[int, int], ...] | None]
    duty: DutyCycle = field(compare=False)
    listen_ms: int = 0  # minimum quiet time before keying

    def in_band(self, channel_profile: int, dial_hz: int, occupied_hz: tuple[int, int]) -> bool:
        """Whether a signal ``occupied_hz`` above the dial falls inside one range."""
        low, high = dial_hz + occupied_hz[0], dial_hz + occupied_hz[1]
        ranges = self.bands_hz.get(channel_profile, ())
        if ranges is None:
            return True
        return any(edge_low <= low and high <= edge_high for edge_low, edge_high in ranges)


class Phase(Enum):
    """A grant's life; see the module's description."""

    READY = "ready"
    CHECKING = "checking"  # the dial being read: nothing transmits yet
    DIALING = "dialing"  # a tune's dial being set: nothing transmits yet
    KEYING = "keying"
    KEYED = "keyed"
    UNKEYING = "unkeying"
    VERIFYING = "verifying"
    ENDED = "ended"


@dataclass(slots=True)
class Grant:
    """One authorized transmission; keys on entry, always unkeys on exit."""

    controller: TxController
    request: TxRequest
    phase: Phase = Phase.READY
    keyed_at: int | None = None
    ended_at: int | None = None  # key-down counted from keyed_at to here
    cut: bool = False  # ended early: its burst counts as not sent
    read_again: bool = False  # PTT was released again while it was read back
    was_busy: bool = False  # the channel, before the key command went out
    tuning: bool = False  # a tune: the radio, not the controller, ends it
    told: bool = False  # ``on_ended`` heard of its end

    async def __aenter__(self) -> Grant:
        await self.controller._key(self)
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.controller._unkey(self)

    async def tune(self) -> bool:
        """Starts the radio's tuner under this grant and waits until it ends; True
        when PTT reads back released before the key-down limit (decision 0090)."""
        return await self.controller._tune(self)

    @property
    def keyed(self) -> bool:
        """Its key-down time is running."""
        return self.keyed_at is not None and self.ended_at is None


class TxController:
    """``TransmitController`` over a radio's PTT (Guide 6.6)."""

    def __init__(
        self,
        clock: Clock,
        scheduler: Scheduler,
        radio: Ptt,
        policy: TxPolicy,
        channel_sensing: bool = True,
        spawn: Spawn = run_now,
        modem: bool = True,
    ) -> None:
        self.clock = clock
        self.scheduler = scheduler
        self.radio = radio
        self.policy = policy
        self.spawn = spawn
        # The adapter's busy detector applies the energy threshold (spec 13.3); the
        # controller keeps its last assessment, (busy, made at), and keys only on
        # a QUIET one at least the listen period old. (None, None): unknown, as
        # at start and after the adapter was lost (decision 0078).
        self.channel_sensing = channel_sensing and modem  # no modem, no busy detector
        self.channel: tuple[bool | None, int | None] = (None, None)
        # A transmission ended early: the modem has to stop at once (decision 0119).
        self.on_cut: Callable[[], None] | None = None
        # Hears of each transmission's end, and why it came early; None: it did not.
        self.on_ended: Callable[[Grant, str | None], None] | None = None
        # Hears each reading of the dial before a transmission.
        self.on_dial: Callable[[int], None] | None = None
        # Hears of each change of the inhibit and what failed; None: it is lifted.
        self.on_inhibit: Callable[[str | None, str], None] | None = None
        self._inhibit_told: str | None = None
        self.inhibited: str | None = None  # reason, until recovered()
        self.unconfirmed = False  # the operator has yet to confirm an untested system
        self.holds: set[str] = set()  # why the station sends nothing by itself now
        # The adapter restarting or failed (spec 13.3): latched apart from the radio's
        # faults, so the adapter's READY never clears a radio fault (decision 0071).
        # The adapter starts not ready: nothing is keyed before it has said READY,
        # or given its first channel assessment, which only a ready adapter does
        # (finding 44; decision 0079). Without a modem there is no adapter to wait
        # for (decision 0089).
        self.adapter_down: str | None = "not_ready" if modem else None
        # (time, what happened), for tests and captures
        self.log: list[tuple[int, str]] = Recent(LINES)
        self._grant: Grant | None = None  # the grant holding the radio
        self._in_flight = 0  # radio operations sent and not yet returned
        self._faults = 0  # times the fault path has run
        self._closing = False

    # -------------------------------------------------------------- contract

    async def request(self, req: TxRequest) -> Grant:
        reason = self._refusal(req)
        if reason is not None:
            self.log.append((self._now(), f"denied {reason}"))
            raise TxDenied(reason)
        return Grant(self, req)

    def channel_assessed(self, busy: bool | None, at_ms: int | None) -> None:
        """The adapter's busy detector assessed the channel at ``at_ms``; None for
        both when no assessment holds any more. An older one never replaces a
        newer one."""
        if busy is not None and at_ms is not None:
            last = self.channel[1]
            if last is not None and at_ms < last:
                return
            grant = self._grant
            if busy and grant is not None and grant.phase is Phase.KEYING:
                assert grant.keyed_at is not None
                grant.was_busy = grant.was_busy or at_ms <= grant.keyed_at
        self.channel = (busy, at_ms)

    def adapter_fault(self, reason: str) -> None:
        """The adapter is restarting or failed: abort a transmission in progress and
        release PTT, and refuse new ones until the adapter reports READY (spec
        13.3). A tune already started is the radio's and is left to it; a tune
        whose dial is still being set never starts the tuner (decision 0090)."""
        self.adapter_down = reason
        self.log.append((self._now(), f"adapter {reason}"))
        if self._grant is not None:
            self.cut(self._grant, f"adapter {reason}")

    def adapter_ready(self) -> None:
        """The adapter reports READY again. Clears only the adapter's own latch; a
        radio fault still needs recovered(), with PTT read back released."""
        if self.adapter_down is not None:
            self.adapter_down = None
            self.log.append((self._now(), "adapter ready"))

    @property
    def idle(self) -> bool:
        """No grant holds the radio and no radio operation is in flight."""
        return self._grant is None and not self._in_flight

    @property
    def transmitting(self) -> bool:
        return self._grant is not None and self._grant.keyed

    async def emergency_stop(self) -> None:
        self._drop("emergency_stop")

    def shut_down(self) -> None:
        """Nothing is transmitted any more; a transmission under way ends early."""
        self._closing = True
        if self._grant is not None:
            self.cut(self._grant, "shutdown")

    def cut(self, grant: Grant, why: str) -> None:
        """Ends a transmission early, if it is keyed or being keyed; a tune is the
        radio's, and is left to it."""
        if grant.phase in (Phase.KEYING, Phase.KEYED) and not grant.tuning:
            self._end_early(grant, why)

    def inhibit(self, reason: str) -> None:
        """A fault found outside the controller, such as start-up's PTT check:
        the one fault path, with its reason."""
        self._drop(reason)

    # ---------------------------------------------------------------- checks

    def _blocked(self) -> str | None:
        """Why nothing may transmit now, whatever is asked: the inhibit, the
        adapter, the radio's health."""
        if self._closing:
            return "shutting_down"
        if self.inhibited is not None:
            return "inhibited"
        if self.unconfirmed:
            return "not_confirmed"
        if self.adapter_down is not None:
            return "adapter_unavailable"
        if not self.radio.healthy:
            return "radio_unhealthy"
        return None

    def _refusal(self, req: TxRequest, grant: Grant | None = None) -> str | None:
        """Why ``req`` may not be sent now; ``grant``: its own, already checking."""
        now = self._now()
        blocked = self._blocked()
        if blocked is not None:
            return blocked
        if self._grant is not grant or self._in_flight or self.radio.keyed:
            return "busy"  # a command still in flight may yet act on the radio
        if self.holds and not req.by_hand:
            return "held"
        if req.channel_profile not in self.policy.authorized:
            return "not_authorized"
        if not self.policy.in_band(req.channel_profile, req.dial_hz, req.occupied_hz):
            return "band"
        if self.channel_sensing:
            busy, since = self.channel
            if busy is None or since is None:
                return "channel_unknown"  # unknown is never clear (spec 3.5 item 6)
            if busy and not req.anyway:
                return "channel_busy"
            if now - since < self.policy.listen_ms and not req.anyway:
                return "listen"
        if req.est_airtime_ms > self.policy.duty.max_keydown_ms:
            return "max_keydown"
        if not self.policy.duty.allows(now, req.est_airtime_ms):
            return "duty_cycle"
        return None

    def retry_at(self, req: TxRequest) -> int | None:
        """When the duty cycle would allow ``req``; None if never."""
        return self.policy.duty.next_allowed_ms(self._now(), req.est_airtime_ms)

    # ------------------------------------------------------------------- PTT

    async def _radio_op[T](
        self, what: str, operation: Callable[[], Awaitable[T]], keep_reason: bool = False
    ) -> T:
        """Runs one radio operation, counted as in flight until it returns. If it
        fails or is cancelled the radio's state is unknown: the fault path runs,
        and the failure or cancellation goes on to the caller. With ``keep_reason``
        an inhibit already latched keeps its reason."""
        self._in_flight += 1
        try:
            return await operation()
        except BaseException as e:
            if isinstance(e, Exception):
                self.log.append((self._now(), f"{what} failed: {e}"))
            else:
                self.log.append((self._now(), f"{what} cancelled"))
            self._drop((keep_reason and self.inhibited) or "ptt_unverified", self.log[-1][1])
            raise
        finally:
            self._in_flight -= 1

    async def _key(self, grant: Grant) -> None:
        reason = self._refusal(grant.request)  # time may have passed since request()
        if reason is not None:
            raise TxDenied(reason)
        await self._check(grant)
        now = self._now()
        grant.keyed_at = now
        grant.phase = Phase.KEYING
        # The watchdog is armed before the radio is keyed, so a key command that
        # hangs is still cut at the limit.
        limit = min(grant.request.est_airtime_ms, self.policy.duty.max_keydown_ms)
        self.scheduler.schedule(now + limit, lambda: self._watchdog(grant))
        try:
            await self._radio_op("key", lambda: self._send_key(grant))
        except Exception as e:  # released and inhibited: refuse the grant
            raise TxDenied("radio_unhealthy") from e
        if grant.phase is not Phase.KEYING:
            # Cut (the watchdog, a fault) while the key command was out: it may have
            # keyed the radio after the unkey.
            self.log.append((self._now(), "keyed after the grant ended"))
            self._drop("ptt_unverified")
            raise TxDenied("key_timeout")
        grant.phase = Phase.KEYED
        if grant.was_busy and not grant.request.anyway:
            self._end_early(grant, "channel busy")
            raise TxDenied("channel_busy")
        self.log.append((now, "keyed"))

    async def _check(self, grant: Grant) -> None:
        """What may have changed since the request (see the module's description);
        raises TxDenied, with nothing keyed."""
        self._grant = grant
        grant.phase = Phase.CHECKING
        try:
            dial_hz = await self._radio_op("dial read", self.radio.where)
        except Exception as e:  # released and inhibited: refuse the grant
            raise TxDenied("radio_unhealthy") from e
        if grant.phase is not Phase.CHECKING:
            raise TxDenied(self._blocked() or "ended")  # a fault ended it meanwhile
        if dial_hz is not None and self.on_dial is not None:
            self.on_dial(dial_hz)
        if dial_hz is not None and dial_hz != grant.request.dial_hz:
            reason: str | None = "dial_moved"
        else:
            reason = self._refusal(grant.request, grant)
        if reason is not None:
            grant.phase = Phase.ENDED
            self._grant = None
            self.log.append((self._now(), f"not keyed {reason}"))
            raise TxDenied(reason)

    async def _send_key(self, grant: Grant) -> None:
        try:
            await self.radio.key()
        finally:
            self._grant = grant  # also after it was cut: this command may have keyed the radio

    async def _tune(self, grant: Grant) -> bool:
        reason = self._refusal(grant.request)  # time may have passed since request()
        if reason is not None:
            raise TxDenied(reason)
        grant.tuning = True
        grant.phase = Phase.DIALING
        self._grant = grant
        try:
            await self._radio_op("dial", lambda: self.radio.dial(grant.request.dial_hz))
        except Exception as e:  # released and inhibited: refuse the grant
            raise TxDenied("radio_unhealthy") from e
        if grant.phase is not Phase.DIALING:
            return False  # a fault ended it while the dial was set: the tuner never starts
        blocked = self._blocked()  # what changed while the dial was set
        if blocked is not None:
            grant.phase = Phase.ENDED
            self._grant = None
            self.log.append((self._now(), f"tune not started: {blocked}"))
            raise TxDenied(blocked)
        now = self._now()
        grant.keyed_at = now
        grant.phase = Phase.KEYING
        limit = min(grant.request.est_airtime_ms, self.policy.duty.max_keydown_ms)
        self.scheduler.schedule(now + limit, lambda: self._watchdog(grant))
        try:
            refused = await self._radio_op("tune", self.radio.tune)
        except Exception as e:  # released and inhibited: refuse the grant
            raise TxDenied("radio_unhealthy") from e
        if grant.phase is not Phase.KEYING:
            return False  # the watchdog or a fault ended it while the command was out
        grant.phase = Phase.KEYED
        self.log.append((now, "tuning"))
        while True:
            try:
                released = await self._radio_op("PTT read-back", self.radio.released)
            except Exception:
                return False  # released and inhibited
            if grant.phase is not Phase.KEYED:
                return False  # past the key-down limit, or a fault, during the readback
            if released:
                break
            refused = None  # it tunes, whatever it answered
        end = self._now()
        grant.ended_at = end
        self.policy.duty.record(now, end)
        grant.phase = Phase.ENDED
        self._grant = None
        if refused is not None:
            self.log.append((end, "tune refused"))
            raise TxDenied("tune_refused") from RuntimeError(refused)
        self.log.append((end, "tuned"))
        return True

    def _watchdog(self, grant: Grant) -> None:
        if grant.phase not in (Phase.KEYING, Phase.KEYED):
            return
        if grant.tuning:
            self._drop("tune_overrun")  # the radio ends its tune; nothing unkeys it
        else:
            self._end_early(grant, "watchdog")

    def _end_early(self, grant: Grant, why: str) -> None:
        """The one rule for every early end of a transmission (see the module's
        description)."""
        reading = grant.cut and grant.phase is Phase.VERIFYING
        grant.cut = True
        grant.phase = Phase.VERIFYING
        self._count_key_down(grant)
        self.log.append((self._now(), f"cut {why}"))
        self._release()
        if self.on_cut is not None:
            try:
                self.on_cut()
            except Exception as e:  # PTT is released and is read back all the same
                self.log.append((self._now(), f"stopping the modem failed: {e}"))
        self._tell_ended(grant, why)
        if reading:
            grant.read_again = True
        else:
            self.spawn(self._confirm_released(grant))

    async def _confirm_released(self, grant: Grant) -> None:
        """Unkeys by the normal command and reads PTT back after an early end."""
        try:
            while True:
                grant.read_again = False
                await self._radio_op("unkey", self.radio.unkey, keep_reason=True)
                released = await self._radio_op(
                    "PTT read-back", self.radio.released, keep_reason=True
                )
                if not grant.read_again:
                    break
        except Exception:
            return  # released again and inhibited; recovery reads PTT back
        finally:
            grant.phase = Phase.ENDED
            if self._grant is grant:
                self._grant = None
        if not released:  # PTT did not drop
            self._drop("ptt_stuck")

    def _count_key_down(self, grant: Grant) -> None:
        if grant.keyed_at is not None and grant.ended_at is None:
            grant.ended_at = self._now()
            self.policy.duty.record(grant.keyed_at, grant.ended_at)

    def _tell_ended(self, grant: Grant, why: str | None) -> None:
        if grant.told or grant.tuning or grant.ended_at is None or self.on_ended is None:
            return
        grant.told = True
        try:
            self.on_ended(grant, why)
        except Exception as e:  # whoever listens has no part in the transmission
            self.log.append((self._now(), f"telling of the end failed: {e}"))

    def _release(self) -> None:
        try:
            self.radio.release()
        except Exception as e:  # what reads PTT back finds it keyed
            self.log.append((self._now(), f"direct PTT release failed: {e}"))

    async def _unkey(self, grant: Grant) -> None:
        """A transmission's own end."""
        if grant.phase not in (Phase.KEYING, Phase.KEYED):
            return  # not keyed, or its end has already begun
        grant.phase = Phase.UNKEYING
        try:
            await self._radio_op("unkey", self.radio.unkey)
        except Exception:
            return  # released and inhibited; the exit itself goes on
        if grant.phase is not Phase.UNKEYING:
            return  # a fault ended it while the command was out
        self._count_key_down(grant)
        self.log.append((self._now(), "unkeyed end"))
        self._tell_ended(grant, None)
        grant.phase = Phase.VERIFYING  # still holding the radio
        try:
            released = await self._radio_op("PTT read-back", self.radio.released)
        except Exception:
            return  # released and inhibited
        if grant.phase is not Phase.VERIFYING:
            return  # a fault ended it during the readback
        if not released:  # PTT did not drop
            self._drop("ptt_stuck")
            return
        grant.phase = Phase.ENDED
        self._grant = None

    def radio_fault(self) -> None:
        """The radio or its control link failed (spec 13.3): stop at once. The
        radio's own health says when it answers again."""
        self._drop("radio_fault")

    def _drop(self, reason: str, detail: str = "") -> None:
        """The fault path, and then its reason is told; ``detail``: what failed."""
        self._stop_at_once(reason)
        self._tell_inhibit(detail)

    def _tell_inhibit(self, detail: str = "") -> None:
        told, self._inhibit_told = self._inhibit_told, self.inhibited
        if self.on_inhibit is None or self.inhibited == told:
            return
        try:
            self.on_inhibit(self.inhibited, detail)
        except Exception as e:
            self.log.append((self._now(), f"telling of the inhibit failed: {e}"))

    def _stop_at_once(self, reason: str) -> None:
        """Stops transmitting. The inhibit is latched first, so no failure of the release
        itself can leave the controller able to key (decision 0071)."""
        now = self._now()
        held = self.inhibited
        if held == "emergency_stop" or (held in HELD and reason not in HELD):
            self.log.append((now, f"{reason} while inhibited {held}"))
        else:
            self.inhibited = reason
            self.log.append((now, f"inhibited {reason}"))
        self._faults += 1
        grant = self._grant
        if (
            grant is not None
            and not grant.tuning
            and (grant.cut or grant.phase in (Phase.KEYING, Phase.KEYED))
        ):
            self._end_early(grant, reason)
            return
        self._grant = None
        if grant is not None:
            self._count_key_down(grant)
            grant.phase = Phase.ENDED
        self._release()
        if grant is not None:
            self._tell_ended(grant, reason)

    async def recovered(self) -> bool:
        """Re-enables transmission only when the radio is healthy and reads back
        unkeyed, with no grant holding the radio and nothing in flight: what those
        still do decides first. A fault during the readback keeps the inhibit; a
        readback that finds PTT keyed takes the fault path, as ``ptt_stuck``, except
        after a tune past its limit, which the radio may still be finishing. An
        inhibit held for the operator is left to ``recover()``."""
        if self.inhibited in HELD:
            return False
        if self._grant is not None or self._in_flight or not self.radio.healthy:
            return False
        return await self._read_back_and_lift() == "ok"

    async def recover(self) -> str:
        """The operator's recovery (decision 0096): "ok" once the inhibit is lifted,
        else why not: ``not_inhibited``, ``radio_busy``, ``radio_unhealthy``,
        ``ptt_stuck`` (PTT read keyed: the fault path again), ``tune_in_progress``
        (PTT read keyed after a tune past its limit: ``tune_overrun`` stays, as
        the radio ends its tune) or ``ptt_unverified`` (no readback, or a fault
        during it: the inhibit stays)."""
        if self.inhibited is None:
            return "not_inhibited"
        if self._grant is not None or self._in_flight:
            return "radio_busy"
        if not self.radio.healthy:
            return "radio_unhealthy"
        self._release()  # again: the operator may have corrected a cause
        return await self._read_back_and_lift()

    async def _read_back_and_lift(self) -> str:
        """PTT read back; lifts the inhibit if released with no fault meanwhile."""
        faults = self._faults
        try:
            released = await self._radio_op("PTT read-back", self.radio.released)
        except Exception:
            return "ptt_unverified"  # cannot verify: stays inhibited
        if self._faults != faults:
            return "ptt_unverified"
        if not released:
            if self.inhibited == "tune_overrun":
                return "tune_in_progress"  # the radio ends its tune (decision 0090)
            self._drop("ptt_stuck")
            return "ptt_stuck"
        self.inhibited = None
        self.log.append((self._now(), "recovered"))
        self._tell_inhibit()
        return "ok"

    def _now(self) -> int:
        return self.clock.monotonic_ms()


if TYPE_CHECKING:
    from pyrsos.gateway.txcontrol.interface import TransmitController

    def _conforms(controller: TxController) -> TransmitController:
        return controller  # mypy proves the controller implements Guide 6.6
