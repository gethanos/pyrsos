# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fake modem adapter with scripted events (Guide 5, T2.2).

Nothing happens on its own: the test decides when each event occurs, so
state-machine tests are exact and need no real time. A submitted job gets a
script, the list of lifecycle states it will report; ``step`` emits the next
state of every open job, ``finish`` runs them all to the end. Received frames,
receive failures, health changes and metrics are injected the same way.

Every event is stamped with the injected clock (Guide 6.4) and queued; the
transport reads them through ``events()``, tests through ``drain()``. The
default scripts follow spec 3.5, which ``JobTracker`` checks; a test that
needs a misbehaving adapter passes its own script, and the fake does not
stop it.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from pyrsos.link_api import (
    AdapterCapabilities,
    AdapterEvent,
    Clock,
    ErrorCategory,
    Health,
    HealthEvent,
    JobEvent,
    JobState,
    Metrics,
    ModemAdapter,
    ProfileRef,
    QueueFull,
    RxFailure,
    RxFrame,
    TimingDecl,
    TxJob,
)

S = JobState

# Spec 3.5 item 3, every event the modem can observe.
SENT: tuple[JobState, ...] = (
    S.ACCEPTED,
    S.QUEUED,
    S.PTT_ON,
    S.TX_STARTED,
    S.TX_COMPLETED,
    S.COMPLETED,
)
SENT_LINK_ACKED: tuple[JobState, ...] = (*SENT[:-1], S.LINK_ACKED, S.COMPLETED)
# K02: the adapter accepts the job but the transmission fails.
TX_FAILS: tuple[JobState, ...] = (S.ACCEPTED, S.QUEUED, S.FAILED)

_ON_AIR_FROM = S.TX_STARTED  # queue depth counts jobs not yet on air
_ORDER = {s: i for i, s in enumerate(SENT_LINK_ACKED)}

Script = Callable[[int, TxJob], Sequence[JobState]]


def pyrsos_sim_capabilities(link_arq: str = "none", max_queue: int = 8) -> AdapterCapabilities:
    """Capabilities shaped like Pyrsos-SIM (spec Appendix A)."""
    return AdapterCapabilities(
        api_version=1,
        profiles=(ProfileRef(0x8001, 1),),
        mtu=256,
        discovery_max=128,
        modes=(0, 1, 2),
        robust_mode=0,
        link_arq=link_arq,
        soft_combining=False,
        max_queue=max_queue,
        timing=TimingDecl("burst_end", "burst_decoded", 10, 10, measured=False),
    )


@dataclass(slots=True)
class FakeJob:
    """A submitted job and how far its script has run."""

    job_id: int
    job: TxJob
    script: tuple[JobState, ...]
    emitted: list[JobState] = field(default_factory=list)

    @property
    def done(self) -> bool:
        return bool(self.emitted) and self.emitted[-1] in (S.COMPLETED, S.FAILED, S.CANCELLED)

    @property
    def on_air(self) -> bool:
        return any(_ORDER.get(s, -1) >= _ORDER[_ON_AIR_FROM] for s in self.emitted)


class FakeAdapter:
    """A ``ModemAdapter`` driven entirely by the test."""

    def __init__(
        self,
        clock: Clock,
        capabilities: AdapterCapabilities | None = None,
        script: Script | None = None,
        *,
        fail_error: ErrorCategory = ErrorCategory.MODEM,
    ) -> None:
        self.clock = clock
        self.capabilities = capabilities or pyrsos_sim_capabilities()
        arq = self.capabilities.link_arq in ("native", "profile")
        default = SENT_LINK_ACKED if arq else SENT
        self.script: Script = script or (lambda _id, _job: default)
        self.fail_error = fail_error
        self.jobs: dict[int, FakeJob] = {}
        self.opened: ProfileRef | None = None
        self.closed = False
        self._next_id = 1
        self._pending: deque[AdapterEvent] = deque()
        self._wakeup: asyncio.Event | None = None

    # ------------------------------------------------------------ the contract

    async def open(self, profile: ProfileRef) -> AdapterCapabilities:
        self.opened = profile
        if profile in self.capabilities.profiles:
            self._emit(HealthEvent(Health.READY))
        else:
            self._emit(HealthEvent(Health.FAILED, ErrorCategory.CONFIG))
        return self.capabilities

    async def close(self) -> None:
        self.closed = True
        self._notify()

    async def submit(self, job: TxJob) -> int:
        """Records the job and returns its ID; emits nothing (Guide 6.4)."""
        if self.queue_depth() >= self.capabilities.max_queue:
            raise QueueFull
        job_id, self._next_id = self._next_id, self._next_id + 1
        self.jobs[job_id] = FakeJob(job_id, job, tuple(self.script(job_id, job)))
        return job_id

    async def cancel(self, job_id: int) -> None:
        """Ends an open job at once; whether bytes went out depends on how far it got."""
        fake = self.jobs.get(job_id)
        if fake is None or fake.done:
            return
        fake.emitted.append(S.CANCELLED)
        self._emit(JobEvent(job_id, S.CANCELLED, self._now(), bytes_on_air=fake.on_air))

    def queue_depth(self) -> int:
        return sum(1 for f in self.jobs.values() if not f.done and not f.on_air)

    def events(self) -> AsyncIterator[AdapterEvent]:
        return self._events()

    async def _events(self) -> AsyncIterator[AdapterEvent]:
        while True:
            while self._pending:
                yield self._pending.popleft()
            if self.closed:
                return
            self._wakeup = asyncio.Event()
            await self._wakeup.wait()

    # ------------------------------------------------------------- the script

    def step(self, job_id: int | None = None) -> int:
        """Emits the next scripted state of one job, or of every open job in
        submission order; returns how many events it emitted."""
        targets = [self.jobs[job_id]] if job_id is not None else list(self.jobs.values())
        count = 0
        for fake in targets:
            if fake.done or len(fake.emitted) >= len(fake.script):
                continue
            state = fake.script[len(fake.emitted)]
            fake.emitted.append(state)
            error = self.fail_error if state is S.FAILED else None
            on_air = fake.on_air if state is S.CANCELLED else None
            self._emit(JobEvent(fake.job_id, state, self._now(), error, on_air))
            count += 1
        return count

    def finish(self, job_id: int | None = None) -> int:
        """Runs one job, or every open job, to the end of its script."""
        total = 0
        while n := self.step(job_id):
            total += n
        return total

    # ------------------------------------------------------- other injections

    def receive(self, frame: bytes, mode: int = 0, snr_db: float | None = None) -> None:
        """One complete Pyrsos frame arrives (spec 3.5 item 2)."""
        self._emit(RxFrame(frame, mode, self._now(), snr_db))

    def receive_failure(self, mode: int | None = 0) -> None:
        self._emit(RxFailure(mode, self._now()))

    def health(self, health: Health, error: ErrorCategory | None = None) -> None:
        self._emit(HealthEvent(health, error))

    def metrics(
        self,
        *,
        snr_db: float | None = None,
        decode_ok: int = 0,
        decode_fail: int = 0,
        mode: int | None = None,
        goodput_bps: float | None = None,
        quality: str | None = None,
        measured: bool = True,
    ) -> None:
        """A metrics report (spec 11.6), stamped now."""
        self._emit(
            Metrics(
                self._now(), snr_db, decode_ok, decode_fail, mode, goodput_bps, quality, measured
            )
        )

    def drain(self) -> list[AdapterEvent]:
        """Every queued event, oldest first, for tests without an event loop."""
        out = list(self._pending)
        self._pending.clear()
        return out

    # ------------------------------------------------------------------ helpers

    def _now(self) -> int:
        return self.clock.monotonic_ms()

    def _emit(self, event: AdapterEvent) -> None:
        self._pending.append(event)
        self._notify()

    def _notify(self) -> None:
        if self._wakeup is not None:
            self._wakeup.set()


if TYPE_CHECKING:

    def _conforms(adapter: FakeAdapter) -> ModemAdapter:
        return adapter  # mypy proves the fake implements the Guide 6.4 contract
