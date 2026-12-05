# SPDX-License-Identifier: AGPL-3.0-or-later
"""The transmit controller, with watchdog and duty cycle (spec 13.3; T2.6, T5.8).

The one path to PTT (Guide 6.6), the same for a simulated and a real radio:
only the radio under it changes. ``request`` checks, in order: emergency stop
and inhibit, radio health, another transmission still keyed, operator
authorization of the channel profile, band edges of the occupied passband,
the listen period, the key-down limit and the duty cycle; any failure raises
``TxDenied`` and keys nothing. A grant arms a watchdog for the planned airtime
or the key-down limit, whichever is shorter, before it keys the radio, and on
exit unkeys, verifies PTT off by reading it back from the radio and records the
key-down time for the duty cycle, even when the body raised.

A radio that stays keyed after an unkey, a key or unkey command that fails, a
readback that cannot be made, or a radio fault during a transmission makes the
controller drop PTT by the most direct path and inhibit transmission until
``recovered()`` reads the radio back unkeyed and healthy (Guide 4, PTT release
paths). It reads time from the injected clock, schedules the watchdog on an
injected scheduler and runs the work of a synchronous event (the watchdog, a
fault) through an injected ``spawn``. The simulated radio never waits, so in
the simulator ``run_now`` completes that work at once and the simulator runs
the controller exactly; on a real radio ``LoopScheduler`` runs it on the event
loop.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from pyrsos.codec.clock import Clock
from pyrsos.gateway.txcontrol.dutycycle import DutyCycle
from pyrsos.gateway.txcontrol.interface import Ptt, TxDenied, TxRequest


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
    bands_hz: Mapping[int, tuple[int, int]]  # channel profile -> allowed edges, absolute Hz
    duty: DutyCycle = field(compare=False)
    listen_ms: int = 0  # minimum quiet time before keying


@dataclass(slots=True)
class Grant:
    """One authorized transmission; keys on entry, always unkeys on exit."""

    controller: TxController
    request: TxRequest
    keyed_at: int | None = None
    ended_at: int | None = None
    cut_by_watchdog: bool = False
    ending: bool = False  # an unkey for it has started

    async def __aenter__(self) -> Grant:
        await self.controller._key(self)
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.controller._unkey(self, "end")

    @property
    def keyed(self) -> bool:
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
        self.channel_sensing = channel_sensing
        self.channel: tuple[bool | None, int | None] = (None, None)
        self.on_cut: Callable[[], None] | None = None  # the watchdog cut PTT
        self.inhibited: str | None = None  # reason, until recovered()
        # The adapter restarting or failed (spec 13.3): latched apart from the radio's
        # faults, so the adapter's READY never clears a radio fault (decision 0071).
        # The adapter starts not ready: nothing is keyed before it has said READY,
        # or given its first channel assessment, which only a ready adapter does
        # (finding 44; decision 0079).
        self.adapter_down: str | None = "not_ready"
        self.log: list[tuple[int, str]] = []  # (time, what happened), for tests and captures
        self._active: Grant | None = None
        self._readbacks = 0  # readbacks of PTT in progress
        self._keys_pending = 0  # key commands sent and not yet returned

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
        self.channel = (busy, at_ms)

    def adapter_fault(self, reason: str) -> None:
        """The adapter is restarting or failed: abort any transmission, release PTT,
        and refuse new ones until the adapter reports READY (spec 13.3)."""
        self.adapter_down = reason
        self.log.append((self._now(), f"adapter {reason}"))
        if self._active is not None:
            self.spawn(self._unkey(self._active, f"adapter {reason}"))

    def adapter_ready(self) -> None:
        """The adapter reports READY again. Clears only the adapter's own latch; a
        radio fault still needs recovered(), with PTT read back released."""
        if self.adapter_down is not None:
            self.adapter_down = None
            self.log.append((self._now(), "adapter ready"))

    async def emergency_stop(self) -> None:
        self._drop("emergency_stop")

    # ---------------------------------------------------------------- checks

    def _refusal(self, req: TxRequest) -> str | None:
        now = self._now()
        if self.inhibited is not None:
            return "inhibited"
        if self.adapter_down is not None:
            return "adapter_unavailable"
        if not self.radio.healthy:
            return "radio_unhealthy"
        if self._active is not None or self._keys_pending or self.radio.keyed:
            return "busy"  # a key command still out may yet key the radio
        if req.channel_profile not in self.policy.authorized:
            return "not_authorized"
        edges = self.policy.bands_hz.get(req.channel_profile)
        low, high = req.dial_hz + req.occupied_hz[0], req.dial_hz + req.occupied_hz[1]
        if edges is None or low < edges[0] or high > edges[1]:
            return "band"
        if self.channel_sensing:
            busy, since = self.channel
            if busy is None or since is None:
                return "channel_unknown"  # unknown is never clear (spec 3.5 item 6)
            if busy:
                return "channel_busy"
            if now - since < self.policy.listen_ms:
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

    async def _key(self, grant: Grant) -> None:
        reason = self._refusal(grant.request)  # time may have passed since request()
        if reason is not None:
            raise TxDenied(reason)
        now = self._now()
        grant.keyed_at = now
        self._active = grant
        # The watchdog is armed before the radio is keyed, so a key command that
        # hangs is still cut at the limit.
        limit = min(grant.request.est_airtime_ms, self.policy.duty.max_keydown_ms)
        self.scheduler.schedule(now + limit, lambda: self._watchdog(grant))
        self._keys_pending += 1
        try:
            await self.radio.key()
        except Exception as e:  # the radio may be keyed or not: release, inhibited
            self.log.append((self._now(), f"key failed: {e}"))
            self._drop("ptt_unverified")
            raise TxDenied("radio_unhealthy") from e
        except BaseException:  # cancelled: the radio may be keyed or not
            self.log.append((self._now(), "key cancelled"))
            self._drop("ptt_unverified")
            raise
        finally:
            self._keys_pending -= 1
        if not grant.keyed:
            # The grant ended (the watchdog, a fault) while the key command was still
            # running: the radio may have keyed after the unkey. Release, inhibited.
            self.log.append((self._now(), "keyed after the grant ended"))
            self._drop("ptt_unverified")
            raise TxDenied("key_timeout")
        self.log.append((now, "keyed"))

    def _watchdog(self, grant: Grant) -> None:
        if grant.keyed and not grant.ending:
            grant.cut_by_watchdog = True
            self.spawn(self._unkey(grant, "watchdog"))
            if self.on_cut is not None:
                self.on_cut()  # the adapter should stop the job too (decision 0079)

    async def _unkey(self, grant: Grant, why: str) -> None:
        if not grant.keyed or grant.ending:
            return
        grant.ending = True
        try:
            await self.radio.unkey()
        except Exception as e:  # the command failed: the strongest release, inhibited
            self.log.append((self._now(), f"unkey failed: {e}"))
            self._drop("ptt_unverified")
            return
        except BaseException:  # cancelled: the unkey may not have reached the radio
            self.log.append((self._now(), "unkey cancelled"))
            self._drop("ptt_unverified")
            raise
        if grant.ended_at is not None:
            return  # dropped while the command ran; the drop has counted it
        assert grant.keyed_at is not None
        now = self._now()
        grant.ended_at = now
        self.policy.duty.record(grant.keyed_at, now)
        self.log.append((now, f"unkeyed {why}"))
        # The grant stays active until PTT reads back released: nothing else keys
        # while the readback is still being made.
        try:
            released = await self._read_back()
        except Exception as e:
            self.log.append((self._now(), f"PTT read-back failed: {e}"))
            self._drop("ptt_unverified")
            return
        except BaseException:  # cancelled before PTT was verified
            self.log.append((self._now(), "PTT read-back cancelled"))
            self._drop("ptt_unverified")
            raise
        if self._active is grant:
            self._active = None
        if not released:  # readback: PTT did not drop
            self._drop("ptt_stuck")

    def radio_fault(self) -> None:
        """The radio or its control link failed (spec 13.3): stop at once. The
        radio's own health says when it answers again."""
        self._drop("radio_fault")

    def _drop(self, reason: str) -> None:
        """Stops transmitting at once. The inhibit is latched first, so no failure
        of the release itself can leave the controller able to key (decision 0071)."""
        now = self._now()
        self.inhibited = reason
        self.log.append((now, f"inhibited {reason}"))
        grant, self._active = self._active, None
        if grant is not None and grant.keyed_at is not None and grant.ended_at is None:
            grant.ended_at = now
            self.policy.duty.record(grant.keyed_at, now)
        try:
            self.radio.release()
        except Exception as e:  # stays inhibited; recovery must verify PTT
            self.log.append((now, f"direct PTT release failed: {e}"))

    async def _read_back(self) -> bool:
        self._readbacks += 1
        try:
            return await self.radio.released()
        finally:
            self._readbacks -= 1

    async def recovered(self) -> bool:
        """Re-enables transmission only when the radio is healthy and reads back
        unkeyed. Refused while a transmission, another readback or a key command
        is still in progress: what they do decides first."""
        if self._active is not None or self._readbacks or self._keys_pending:
            return False
        try:
            safe = self.radio.healthy and await self._read_back()
        except Exception:
            return False  # cannot verify: stays inhibited
        if not safe:
            return False
        self.inhibited = None
        self.log.append((self._now(), "recovered"))
        return True

    def _now(self) -> int:
        return self.clock.monotonic_ms()


if TYPE_CHECKING:
    from pyrsos.gateway.txcontrol.interface import TransmitController

    def _conforms(controller: TxController) -> TransmitController:
        return controller  # mypy proves the controller implements Guide 6.6
