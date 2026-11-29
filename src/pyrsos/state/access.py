# SPDX-License-Identifier: AGPL-3.0-or-later
"""Channel access for one transmission (spec 6.2; T3.2).

Before transmitting on a shared channel the station waits until the channel
has been quiet for the listen period, then a random backoff; if the channel
turns busy meanwhile it starts listening again. Waiting is bounded: after
the maximum deferral the attempt fails and the operator is told the channel
is busy. A station never transmits because it has waited long enough.

The channel is UNKNOWN, BUSY or QUIET (decision 0078). With a busy detector
the station starts UNKNOWN and listens only from a QUIET assessment, each
stamped with when it was made: unknown is never clear (spec 3.5 item 6). An
assessment older than the latest one is late and ignored; losing the adapter
makes the channel unknown again. Without a busy detector, which the adapter
declares, the channel stays unknown and the station relies on the listen
period and backoff alone (spec 6.2: busy detection "where available").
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


class Assessment(enum.Enum):
    UNKNOWN = "unknown"  # no assessment yet, or the adapter was lost
    BUSY = "busy"
    QUIET = "quiet"


class Access(enum.Enum):
    IDLE = "idle"
    LISTENING = "listening"  # waiting for the channel to stay quiet
    BACKING_OFF = "backing_off"
    CLEAR = "clear"  # may transmit now
    FAILED = "failed"  # channel busy for the maximum deferral


@dataclass(frozen=True, slots=True)
class AccessState:
    phase: Access = Access.IDLE
    channel: Assessment = Assessment.UNKNOWN  # as the busy detector last assessed it
    assessed_ms: int | None = None  # when that assessment was made
    quiet_since_ms: int = 0
    wanted_ms: int = 0


@dataclass(frozen=True, slots=True)
class WantToSend(Event):
    pass


@dataclass(frozen=True, slots=True)
class ChannelBusy(Event):
    at_ms: int  # when the assessment was made


@dataclass(frozen=True, slots=True)
class ChannelQuiet(Event):
    at_ms: int  # when the assessment was made


@dataclass(frozen=True, slots=True)
class ChannelUnknown(Event):
    """No assessment can be trusted any more: the adapter restarted or failed."""


@dataclass(frozen=True, slots=True)
class Sent(Event):
    """The transmission went out; the next one starts from IDLE."""


@dataclass(frozen=True, slots=True)
class ChannelAccess:
    listen_ms: int = LISTEN_MS
    backoff_ms: int = BACKOFF_MS
    max_deferral_ms: int = MAX_DEFERRAL_MS
    sensing: bool = True  # the adapter has a busy detector (it declares so)

    def step(self, state: AccessState, event: Event, now_ms: int) -> Step[AccessState]:
        if isinstance(event, ChannelBusy | ChannelQuiet):
            if state.assessed_ms is not None and event.at_ms < state.assessed_ms:
                return Step(state)  # late: a newer assessment already holds
            if isinstance(event, ChannelBusy):
                return self._busy(replace(state, assessed_ms=event.at_ms))
            return self._quiet(replace(state, assessed_ms=event.at_ms), event.at_ms, now_ms)
        if isinstance(event, ChannelUnknown):
            return self._busy(replace(state, channel=Assessment.UNKNOWN), Assessment.UNKNOWN)
        if isinstance(event, WantToSend) and state.phase in (Access.IDLE, Access.FAILED):
            new = replace(state, phase=Access.LISTENING, wanted_ms=now_ms)
            if not self.sensing:  # no detector: the listen period runs from now
                new = replace(new, quiet_since_ms=now_ms)
            deadline = StartTimer("deferral", now_ms + self.max_deferral_ms)
            return self._listen(new, now_ms, deadline)
        if isinstance(event, Sent):
            return Step(replace(state, phase=Access.IDLE), (CancelTimer("deferral"),))
        if not isinstance(event, TimerFired):
            return Step(state)
        if event.name == "deferral" and state.phase in (Access.LISTENING, Access.BACKING_OFF):
            cancel = (CancelTimer("listen"), CancelTimer("backoff"))
            return Step(replace(state, phase=Access.FAILED), (*cancel, Notify("channel_busy")))
        if event.name == "listen" and state.phase is Access.LISTENING and self._clear(state):
            return Step(
                replace(state, phase=Access.BACKING_OFF),
                (StartBackoff("backoff", 0, self.backoff_ms),),
            )
        if event.name == "backoff" and state.phase is Access.BACKING_OFF and self._clear(state):
            return Step(
                replace(state, phase=Access.CLEAR),
                (CancelTimer("deferral"), Notify("clear_to_send")),
            )
        return Step(state)

    def _clear(self, state: AccessState) -> bool:
        """Whether the channel may count as quiet: assessed QUIET, or, without a
        busy detector, simply not known to be busy. Unknown is never clear when
        there is a detector that could say otherwise."""
        return state.channel is Assessment.QUIET if self.sensing else True

    def _listen(self, state: AccessState, now_ms: int, *extra: StartTimer) -> Step[AccessState]:
        if not self._clear(state):
            return Step(state, extra)  # wait for a QUIET assessment
        start = max(now_ms, state.quiet_since_ms + self.listen_ms)
        return Step(state, (*extra, StartTimer("listen", start)))

    def _busy(self, state: AccessState, channel: Assessment = Assessment.BUSY) -> Step[AccessState]:
        """The channel is busy, or can no longer be judged: listening starts over."""
        new = replace(state, channel=channel)
        if state.phase is Access.BACKING_OFF:  # heard something: listen again
            return Step(replace(new, phase=Access.LISTENING), (CancelTimer("backoff"),))
        if state.phase is Access.LISTENING:
            return Step(new, (CancelTimer("listen"),))
        return Step(new)

    def _quiet(self, state: AccessState, at_ms: int, now_ms: int) -> Step[AccessState]:
        """Quiet since the assessment was made, not since it arrived."""
        was_clear = self._clear(state)
        new = replace(state, channel=Assessment.QUIET, quiet_since_ms=at_ms)
        if state.phase is Access.LISTENING and not was_clear:
            return self._listen(new, now_ms)
        return Step(new)
