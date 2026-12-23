# SPDX-License-Identifier: AGPL-3.0-or-later
"""Loopback adapter: Pyrsos-SIM bursts over a perfect in-memory link (T2.3).

Every adapter attached to a ``LoopbackLink`` hears every burst the others
send, encoded and decoded with the Appendix A.3 format, so frames arrive
with exactly the boundaries they were sent with. Nothing is lost, delayed,
duplicated or reordered here; the channel models of T2.4 and the simulator
of T2.5 add that. No time passes: events carry the injected clock's time.

Each adapter sends its queued jobs one at a time, in order, as one data burst
each: accepted, queued, ptt_on, tx_started, then delivery to the other
adapters, then tx_completed and completed. Transmission starts on the event
loop after ``submit()`` returns, never inside it (Guide 6.4). A job the
profile cannot carry (more than 8 frames, a frame above the MTU, a burst
longer than 10 s) fails with category ``config``. Rate bursts (A.5) are not
sent and are ignored on receipt until rate control arrives (T4.9).
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

from pyrsos.adapters.sim import profile as sim_profile
from pyrsos.adapters.sim.burst import BurstError, DataBurst, decode_burst, encode_burst
from pyrsos.link_api import (
    AdapterCapabilities,
    AdapterEvent,
    Clock,
    ErrorCategory,
    Health,
    HealthEvent,
    JobEvent,
    JobState,
    ModemAdapter,
    ProfileRef,
    QueueFull,
    RxFailure,
    RxFrame,
    TxJob,
)

S = JobState


class LoopbackLink:
    """A perfect shared channel: a burst sent by one adapter reaches all others."""

    def __init__(self) -> None:
        self.adapters: list[LoopbackAdapter] = []
        self.bursts: list[bytes] = []  # every burst sent, in order, for tests

    def attach(self, adapter: LoopbackAdapter) -> None:
        self.adapters.append(adapter)

    def send(self, sender: LoopbackAdapter, burst: bytes) -> None:
        self.bursts.append(burst)
        for adapter in self.adapters:
            if adapter is not sender:
                adapter.hear(burst)


class LoopbackAdapter:
    """A ``ModemAdapter`` for Pyrsos-SIM over a ``LoopbackLink``."""

    def __init__(
        self,
        clock: Clock,
        link: LoopbackLink,
        capabilities: AdapterCapabilities | None = None,
        data_mode: int = sim_profile.ROBUST_MODE,
    ) -> None:
        self.clock = clock
        self.link = link
        self.capabilities = capabilities or sim_profile.capabilities()
        self.data_mode = data_mode  # mode for jobs that are not robust
        self.closed = False
        self._next_id = 1
        self._queue: deque[tuple[int, TxJob]] = deque()
        self._scheduled = False
        self._pending: deque[AdapterEvent] = deque()
        self._wakeup: asyncio.Event | None = None
        link.attach(self)

    # ------------------------------------------------------------ the contract

    async def open(self, profile: ProfileRef) -> AdapterCapabilities:
        if profile in self.capabilities.profiles:
            self._emit(HealthEvent(Health.READY, at_ms=self.clock.monotonic_ms()))
        else:
            self._emit(HealthEvent(Health.FAILED, ErrorCategory.CONFIG))
        return self.capabilities

    async def close(self) -> None:
        self.closed = True
        self._notify()

    async def submit(self, job: TxJob) -> int:
        if self.queue_depth() >= self.capabilities.max_queue:
            raise QueueFull
        job_id, self._next_id = self._next_id, self._next_id + 1
        self._queue.append((job_id, job))
        if not self._scheduled:
            self._scheduled = True
            asyncio.get_running_loop().call_soon(self._transmit_queued)
        return job_id

    async def cancel(self, job_id: int) -> None:
        for entry in self._queue:
            if entry[0] == job_id:
                self._queue.remove(entry)
                self._emit(JobEvent(job_id, S.CANCELLED, self._now(), bytes_on_air=False))
                return

    def fits(self, job: TxJob) -> bool:
        try:
            encode_burst(DataBurst(self._mode(job), job.frames))
        except BurstError:
            return False
        return True

    def queue_depth(self) -> int:
        return len(self._queue)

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

    # ------------------------------------------------------------ transmitting

    def _transmit_queued(self) -> None:
        self._scheduled = False
        while self._queue:
            job_id, job = self._queue.popleft()
            self._transmit(job_id, job)

    def _mode(self, job: TxJob) -> int:
        return self.capabilities.robust_mode if job.robust else self.data_mode

    def _transmit(self, job_id: int, job: TxJob) -> None:
        now = self._now()
        mode = self._mode(job)
        try:
            burst = encode_burst(DataBurst(mode, job.frames))
        except BurstError:
            for state in (S.ACCEPTED, S.FAILED):
                error = ErrorCategory.CONFIG if state is S.FAILED else None
                self._emit(JobEvent(job_id, state, now, error))
            return
        for state in (S.ACCEPTED, S.QUEUED, S.PTT_ON, S.TX_STARTED):
            self._emit(JobEvent(job_id, state, now))
        self.link.send(self, burst)
        for state in (S.TX_COMPLETED, S.COMPLETED):
            self._emit(JobEvent(job_id, state, self._now()))

    # --------------------------------------------------------------- receiving

    def hear(self, burst: bytes) -> None:
        """A burst from another adapter on the link (spec 3.5 item 2)."""
        if self.closed:
            return
        try:
            decoded = decode_burst(burst)
        except BurstError:
            self._emit(RxFailure(None, self._now()))
            return
        if isinstance(decoded, DataBurst):
            for frame in decoded.frames:
                self._emit(RxFrame(frame, decoded.mode, self._now(), None))

    # ----------------------------------------------------------------- helpers

    def drain(self) -> list[AdapterEvent]:
        """Every queued event, oldest first, for tests."""
        out = list(self._pending)
        self._pending.clear()
        return out

    def _now(self) -> int:
        return self.clock.monotonic_ms()

    def _emit(self, event: AdapterEvent) -> None:
        self._pending.append(event)
        self._notify()

    def _notify(self) -> None:
        if self._wakeup is not None:
            self._wakeup.set()


if TYPE_CHECKING:

    def _conforms(adapter: LoopbackAdapter) -> ModemAdapter:
        return adapter  # mypy proves the loopback implements the Guide 6.4 contract
