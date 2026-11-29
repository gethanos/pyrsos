# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pure state machine contract (Guide 6.3, spec 15.1)."""

from dataclasses import dataclass
from typing import Protocol

from pyrsos.codec import Frame


@dataclass(frozen=True, slots=True)
class Event: ...  # FrameReceived, TimerFired, LocalRequest, JobEvent, AppDecision


@dataclass(frozen=True, slots=True)
class Action: ...  # SendFrame, StartTimer, CancelTimer, DeliverRecord, Notify, Close


@dataclass(frozen=True, slots=True)
class SendFrame(Action):
    frame: Frame
    robust: bool = True  # must use the link profile's robust mode
    priority: int = 0  # 0 control, 1 interactive, 2 normal, 3 bulk
    # The frame must not reach the radio at or after this time (a record's expiry):
    # however long it waits in the queue, it never goes out late (decision 0072).
    not_after_ms: int | None = None


@dataclass(frozen=True, slots=True)
class Resend(SendFrame):
    """A frame that repeats what an admitted record already sent (a fragment
    retransmission, a RECORD_CANCEL): the scheduler sends it before new data
    of any class (decision 0044)."""


@dataclass(frozen=True, slots=True)
class StartTimer(Action):
    name: str
    at_ms: int  # absolute monotonic deadline


@dataclass(frozen=True, slots=True)
class CancelTimer(Action):
    name: str


@dataclass(frozen=True, slots=True)
class StartBackoff(Action):
    """A timer at now + ``base_ms`` + a random delay from 0 to ``jitter_ms``.

    The runtime draws the delay from the run's seeded randomness (full
    jitter, spec 6.2), so the machine stays pure (decision 0023)."""

    name: str
    base_ms: int
    jitter_ms: int


@dataclass(frozen=True, slots=True)
class Notify(Action):
    """Something the application or operator must learn (decision 0023)."""

    kind: str  # e.g. "connected", "rejected", "unsupported_feature", "closed"
    reason: int | None = None
    retry_after_s: int | None = None


@dataclass(frozen=True, slots=True)
class TimerFired(Event):
    name: str
    now_ms: int


@dataclass(frozen=True, slots=True)
class Step[S]:
    state: S  # the machine's new immutable state
    actions: tuple[Action, ...] = ()


class Machine[S, E: Event](Protocol):
    """One machine type per state type S and event type E, so a machine can
    never be handed another machine's state or events (decision 0005)."""

    def step(self, state: S, event: E, now_ms: int) -> Step[S]:
        """Pure: same inputs give the same outputs. No I/O, no clock, no randomness
        except through values carried in the event."""
