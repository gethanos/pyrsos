# SPDX-License-Identifier: AGPL-3.0-or-later
"""Transmit-job lifecycle and backpressure checks (spec 3.5 items 3-5, 11.3).

``JobTracker`` sits between an adapter and the transport. It accepts an
adapter's job events only in the order spec 3.5 allows, and keeps the
transport from submitting past the adapter's declared queue depth. It reads
no clock and does no I/O; the runtime feeds it what the adapter reports.

An illegal event is an adapter bug, not protocol input, and never reaches the
state machines: ``observe`` returns a ``Violation``, leaves the job unchanged,
and the runtime discards the event, counts it and reports the adapter as
degraded (decision 0016).
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field

from pyrsos.link_api.interface import (
    AdapterCapabilities,
    JobEvent,
    JobState,
    ModemAdapter,
    QueueFull,
    TxJob,
)

# spec 3.5 item 3: the order in which a job's events may arrive. A modem may
# omit events it cannot observe, but never reorders or repeats them.
ORDER: dict[JobState, int] = {
    JobState.ACCEPTED: 0,
    JobState.QUEUED: 1,
    JobState.PTT_ON: 2,
    JobState.TX_STARTED: 3,
    JobState.TX_COMPLETED: 4,
    JobState.LINK_ACKED: 5,
    JobState.COMPLETED: 6,
    JobState.FAILED: 6,
    JobState.CANCELLED: 6,
}
TERMINAL = frozenset({JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED})
_LINK_ARQ = frozenset({"native", "profile"})  # spec 11.3: "none" never reports link_acked


class Fault(enum.Enum):
    """Why an adapter report broke the contract."""

    UNKNOWN_JOB = "unknown_job"  # an ID that was never submitted, or already ended
    DUPLICATE_JOB_ID = "duplicate_job_id"  # submit() returned an ID still in use
    OUT_OF_ORDER = "out_of_order"  # not later in ORDER than the previous event
    LINK_ACK_WITHOUT_ARQ = "link_ack_without_arq"
    TIME_WENT_BACK = "time_went_back"  # at_ms earlier than the job's previous event
    ERROR_NOT_ON_FAILED = "error_not_on_failed"  # error category on a non-FAILED event
    BYTES_ON_AIR_MISSING = "bytes_on_air_missing"  # CANCELLED without bytes_on_air
    BYTES_ON_AIR_NOT_ON_CANCELLED = "bytes_on_air_not_on_cancelled"
    CANCEL_CONTRADICTS_TX = "cancel_contradicts_tx"  # no bytes on air after tx_completed
    QUEUE_OVERFLOW = "queue_overflow"  # more queued jobs than max_queue


@dataclass(frozen=True, slots=True)
class Violation:
    job_id: int | None
    fault: Fault
    detail: str = ""


@dataclass(slots=True)
class _Job:
    state: JobState | None  # None until the first event
    at_ms: int
    transmitted: bool = False  # tx_started or later was reported


@dataclass(slots=True)
class JobTracker:
    """Lifecycle state of every open job of one adapter.

    Terminal jobs are forgotten, so memory is bounded by the jobs in flight; a
    late event for a forgotten job is ``UNKNOWN_JOB``, as it should be.
    """

    capabilities: AdapterCapabilities
    _jobs: dict[int, _Job] = field(default_factory=dict, repr=False)

    # ---------------------------------------------------------- backpressure

    def has_room(self, queue_depth: int) -> bool:
        """Whether a submit is allowed at ``queue_depth`` (spec 3.5 item 4)."""
        return queue_depth < self.capabilities.max_queue

    def check_depth(self, queue_depth: int) -> Violation | None:
        """An adapter reporting more queued jobs than it declared is broken."""
        if queue_depth > self.capabilities.max_queue:
            detail = f"depth {queue_depth} > max_queue {self.capabilities.max_queue}"
            return Violation(None, Fault.QUEUE_OVERFLOW, detail)
        return None

    # ------------------------------------------------------------- lifecycle

    def submitted(self, job_id: int, at_ms: int) -> Violation | None:
        """Registers the ID ``submit()`` returned, before any of its events."""
        if job_id in self._jobs:
            return Violation(job_id, Fault.DUPLICATE_JOB_ID)
        self._jobs[job_id] = _Job(None, at_ms)
        return None

    def observe(self, event: JobEvent) -> Violation | None:
        """Accepts ``event`` if spec 3.5 allows it; otherwise changes nothing."""
        job = self._jobs.get(event.job_id)
        if job is None:
            return Violation(event.job_id, Fault.UNKNOWN_JOB, event.state.value)
        fault = self._fault(job, event)
        if fault is not None:
            return Violation(event.job_id, fault, f"{job.state} -> {event.state.value}")
        if event.state in TERMINAL:
            del self._jobs[event.job_id]
            return None
        job.state, job.at_ms = event.state, event.at_ms
        job.transmitted = job.transmitted or ORDER[event.state] >= ORDER[JobState.TX_STARTED]
        return None

    def _fault(self, job: _Job, event: JobEvent) -> Fault | None:
        state = event.state
        if job.state is not None and ORDER[state] <= ORDER[job.state]:
            return Fault.OUT_OF_ORDER
        if event.at_ms < job.at_ms:
            return Fault.TIME_WENT_BACK
        if state is JobState.LINK_ACKED and self.capabilities.link_arq not in _LINK_ARQ:
            return Fault.LINK_ACK_WITHOUT_ARQ
        if event.error is not None and state is not JobState.FAILED:
            return Fault.ERROR_NOT_ON_FAILED
        if state is JobState.CANCELLED:
            if event.bytes_on_air is None:
                return Fault.BYTES_ON_AIR_MISSING
            sent_all = job.state is not None and ORDER[job.state] >= ORDER[JobState.TX_COMPLETED]
            if sent_all and not event.bytes_on_air:
                return Fault.CANCEL_CONTRADICTS_TX
        elif event.bytes_on_air is not None:
            return Fault.BYTES_ON_AIR_NOT_ON_CANCELLED
        return None

    # ---------------------------------------------------------------- queries

    def state(self, job_id: int) -> JobState | None:
        """The last accepted event of an open job, or None (unknown, ended, or no event yet)."""
        job = self._jobs.get(job_id)
        return None if job is None else job.state

    def is_open(self, job_id: int) -> bool:
        return job_id in self._jobs

    def transmitted(self, job_id: int) -> bool:
        """Whether the adapter has reported the job on air (tx_started or later).

        Acceptance and queueing are never evidence of transmission (spec 3.5).
        """
        job = self._jobs.get(job_id)
        return job is not None and job.transmitted

    def __len__(self) -> int:
        return len(self._jobs)


async def submit_job(
    adapter: ModemAdapter, tracker: JobTracker, job: TxJob, now_ms: int
) -> tuple[int, Violation | None]:
    """Submits ``job`` unless the adapter's queue is full, and registers its ID.

    Raises QueueFull without calling the adapter when ``queue_depth()`` is at
    ``max_queue``, and passes on the adapter's own QueueFull: a full queue is
    always a refusal the caller sees, never a silent drop (spec 3.5 item 4).
    The ID is registered before this coroutine yields again, so no event of
    the job can be observed first, provided the adapter keeps the Guide 6.4
    rule and emits nothing for a job before ``submit()`` returns.
    """
    if not tracker.has_room(adapter.queue_depth()):
        raise QueueFull
    job_id = await adapter.submit(job)
    violation = tracker.submitted(job_id, now_ms)
    if violation is None:
        violation = tracker.check_depth(adapter.queue_depth())
    return job_id, violation
