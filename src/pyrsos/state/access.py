# SPDX-License-Identifier: AGPL-3.0-or-later
"""Channel access for one transmission (spec 6.2; T3.2).

Before transmitting on a shared channel the station waits until the channel
has been quiet for the listen period, then a random backoff; if the channel
turns busy meanwhile it starts listening again. Waiting is bounded: after
the maximum deferral the attempt fails and the operator is told the channel
is busy. A station never transmits because it has waited long enough.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, replace

from pyrsos.state.interface import (
    CancelTimer,
    Event,
    Notify,
    StartBackoff,
    StartTimer,
    Step,
    TimerFired,
)

LISTEN_MS = 300  # minimum quiet time; the Pyrsos-SIM turnaround guard (A.4)
BACKOFF_MS = 2_000  # random backoff after the listen period, 0 to this
MAX_DEFERRAL_MS = 30_000  # spec 6.2, 9.4


class Access(enum.Enum):
    IDLE = "idle"
    LISTENING = "listening"  # waiting for the channel to stay quiet
    BACKING_OFF = "backing_off"
    CLEAR = "clear"  # may transmit now
    FAILED = "failed"  # channel busy for the maximum deferral


@dataclass(frozen=True, slots=True)
class AccessState:
    phase: Access = Access.IDLE
    busy: bool = False  # the channel as the busy detector last reported it
    quiet_since_ms: int = 0
    wanted_ms: int = 0


@dataclass(frozen=True, slots=True)
class WantToSend(Event):
    pass


@dataclass(frozen=True, slots=True)
class ChannelBusy(Event):
    pass


@dataclass(frozen=True, slots=True)
class ChannelQuiet(Event):
    pass


@dataclass(frozen=True, slots=True)
class Sent(Event):
    """The transmission went out; the next one starts from IDLE."""


@dataclass(frozen=True, slots=True)
class ChannelAccess:
    listen_ms: int = LISTEN_MS
    backoff_ms: int = BACKOFF_MS
    max_deferral_ms: int = MAX_DEFERRAL_MS

    def step(self, state: AccessState, event: Event, now_ms: int) -> Step[AccessState]:
        if isinstance(event, ChannelBusy):
            return self._busy(state)
        if isinstance(event, ChannelQuiet):
            return self._quiet(state, now_ms)
        if isinstance(event, WantToSend) and state.phase in (Access.IDLE, Access.FAILED):
            new = replace(state, phase=Access.LISTENING, wanted_ms=now_ms)
            deadline = StartTimer("deferral", now_ms + self.max_deferral_ms)
            return self._listen(new, now_ms, deadline)
        if isinstance(event, Sent):
            return Step(replace(state, phase=Access.IDLE), (CancelTimer("deferral"),))
        if not isinstance(event, TimerFired):
            return Step(state)
        if event.name == "deferral" and state.phase in (Access.LISTENING, Access.BACKING_OFF):
            cancel = (CancelTimer("listen"), CancelTimer("backoff"))
            return Step(replace(state, phase=Access.FAILED), (*cancel, Notify("channel_busy")))
        if event.name == "listen" and state.phase is Access.LISTENING and not state.busy:
            return Step(
                replace(state, phase=Access.BACKING_OFF),
                (StartBackoff("backoff", 0, self.backoff_ms),),
            )
        if event.name == "backoff" and state.phase is Access.BACKING_OFF and not state.busy:
            return Step(
                replace(state, phase=Access.CLEAR),
                (CancelTimer("deferral"), Notify("clear_to_send")),
            )
        return Step(state)

    def _listen(self, state: AccessState, now_ms: int, *extra: StartTimer) -> Step[AccessState]:
        if state.busy:
            return Step(state, extra)  # wait for ChannelQuiet
        start = max(now_ms, state.quiet_since_ms + self.listen_ms)
        return Step(state, (*extra, StartTimer("listen", start)))

    def _busy(self, state: AccessState) -> Step[AccessState]:
        new = replace(state, busy=True)
        if state.phase is Access.BACKING_OFF:  # heard something: listen again
            return Step(replace(new, phase=Access.LISTENING), (CancelTimer("backoff"),))
        if state.phase is Access.LISTENING:
            return Step(new, (CancelTimer("listen"),))
        return Step(new)

    def _quiet(self, state: AccessState, now_ms: int) -> Step[AccessState]:
        new = replace(state, busy=False, quiet_since_ms=now_ms)
        if state.phase is Access.LISTENING and state.busy:
            return self._listen(new, now_ms)
        return Step(new)
