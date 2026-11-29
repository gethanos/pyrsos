# SPDX-License-Identifier: AGPL-3.0-or-later
"""Simulated transmit controller with watchdog and duty cycle (spec 13.3; T2.6).

The one path to PTT (Guide 6.6). ``request`` checks, in order: emergency
stop and inhibit, radio health, another transmission still keyed, operator
authorization of the channel profile, band edges of the occupied passband,
the listen period, the key-down limit and the duty cycle; any failure raises
``TxDenied`` and keys nothing. A grant keys the simulated radio on entry,
arms a watchdog for the planned airtime or the key-down limit, whichever is
shorter, and on exit unkeys, verifies PTT off by readback and records the
key-down time for the duty cycle, even when the body raised.

A radio that stays keyed after an unkey, or a radio fault during a
transmission, makes the controller drop PTT by the most direct path and
inhibit transmission until ``recovered()`` confirms the radio is unkeyed
(Guide 4, PTT release paths). It reads time from the injected clock and
schedules the watchdog on an injected scheduler, so the simulator runs it
exactly.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from pyrsos.codec.clock import Clock
from pyrsos.gateway.txcontrol.dutycycle import DutyCycle
from pyrsos.gateway.txcontrol.interface import TxDenied, TxRequest


class Scheduler(Protocol):
    def schedule(self, at_ms: int, action: Callable[[], None]) -> None: ...


@dataclass(slots=True)
class SimRadio:
    """A radio's PTT as the controller sees it, with faults to inject."""

    keyed: bool = False
    healthy: bool = True
    stuck: bool = False  # an unkey command does not take effect
    keyed_count: int = 0

    def key(self) -> None:
        self.keyed = True
        self.keyed_count += 1

    def unkey(self) -> None:
        if not self.stuck:
            self.keyed = False

    def hard_release(self) -> None:
        """The most direct path, such as dropping the serial PTT line."""
        self.keyed = False


@dataclass(frozen=True, slots=True)
class TxPolicy:
    """Operator authorization and limits for one station (spec 13.3)."""

    authorized: frozenset[int]  # channel profiles the operator authorized
    bands_hz: Mapping[int, tuple[int, int]]  # channel profile -> allowed edges, absolute Hz
    duty: DutyCycle = field(compare=False)
    listen_ms: int = 0  # minimum quiet time before keying


@dataclass(slots=True)
class SimGrant:
    """One authorized transmission; keys on entry, always unkeys on exit."""

    controller: SimTransmitController
    request: TxRequest
    keyed_at: int | None = None
    ended_at: int | None = None
    cut_by_watchdog: bool = False

    async def __aenter__(self) -> SimGrant:
        self.controller._key(self)
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.controller._unkey(self, "end")

    @property
    def keyed(self) -> bool:
        return self.keyed_at is not None and self.ended_at is None


class SimTransmitController:
    """``TransmitController`` over a ``SimRadio`` (Guide 6.6)."""

    def __init__(
        self,
        clock: Clock,
        scheduler: Scheduler,
        radio: SimRadio,
        policy: TxPolicy,
        channel_sensing: bool = True,
    ) -> None:
        self.clock = clock
        self.scheduler = scheduler
        self.radio = radio
        self.policy = policy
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
        self._active: SimGrant | None = None

    # -------------------------------------------------------------- contract

    async def request(self, req: TxRequest) -> SimGrant:
        reason = self._refusal(req)
        if reason is not None:
            self.log.append((self._now(), f"denied {reason}"))
            raise TxDenied(reason)
        return SimGrant(self, req)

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
            self._unkey(self._active, f"adapter {reason}")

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
        if self._active is not None or self.radio.keyed:
            return "busy"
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

    def _key(self, grant: SimGrant) -> None:
        reason = self._refusal(grant.request)  # time may have passed since request()
        if reason is not None:
            raise TxDenied(reason)
        now = self._now()
        self.radio.key()
        grant.keyed_at = now
        self._active = grant
        limit = min(grant.request.est_airtime_ms, self.policy.duty.max_keydown_ms)
        self.scheduler.schedule(now + limit, lambda: self._watchdog(grant))
        self.log.append((now, "keyed"))

    def _watchdog(self, grant: SimGrant) -> None:
        if grant.keyed:
            grant.cut_by_watchdog = True
            self._unkey(grant, "watchdog")
            if self.on_cut is not None:
                self.on_cut()  # the adapter should stop the job too (decision 0079)

    def _unkey(self, grant: SimGrant, why: str) -> None:
        if not grant.keyed:
            return
        now = self._now()
        try:
            self.radio.unkey()
        except Exception as e:  # the command failed: the strongest release, inhibited
            self.log.append((now, f"unkey failed: {e}"))
            self._drop("ptt_unverified")
            return
        assert grant.keyed_at is not None
        grant.ended_at = now
        self._active = None
        self.policy.duty.record(grant.keyed_at, now)
        self.log.append((now, f"unkeyed {why}"))
        try:
            still_keyed = self.radio.keyed
        except Exception as e:
            self.log.append((now, f"PTT read-back failed: {e}"))
            self._drop("ptt_unverified")
            return
        if still_keyed:  # readback: PTT did not drop
            self._drop("ptt_stuck")

    def radio_fault(self) -> None:
        """The radio or its control link failed (spec 13.3): stop at once."""
        self.radio.healthy = False
        self._drop("radio_fault")

    def _drop(self, reason: str) -> None:
        """Stops transmitting at once. The inhibit is latched first, so no failure
        of the release itself can leave the controller able to key (decision 0071)."""
        now = self._now()
        self.inhibited = reason
        self.log.append((now, f"inhibited {reason}"))
        if self._active is not None:
            grant = self._active
            self._active = None
            if grant.keyed_at is not None:
                grant.ended_at = now
                self.policy.duty.record(grant.keyed_at, now)
        try:
            self.radio.hard_release()
        except Exception as e:  # stays inhibited; recovery must verify PTT
            self.log.append((now, f"direct PTT release failed: {e}"))

    def recovered(self) -> bool:
        """Re-enables transmission only when the radio reads back unkeyed and healthy."""
        try:
            unsafe = self.radio.keyed or not self.radio.healthy
        except Exception:
            return False  # cannot verify: stays inhibited
        if unsafe:
            return False
        self.inhibited = None
        self.log.append((self._now(), "recovered"))
        return True

    def _now(self) -> int:
        return self.clock.monotonic_ms()


if TYPE_CHECKING:
    from pyrsos.gateway.txcontrol.interface import TransmitController

    def _conforms(controller: SimTransmitController) -> TransmitController:
        return controller  # mypy proves the simulated controller implements Guide 6.6
