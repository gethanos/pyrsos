# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the adapters of modems that work on sound have in common (Guide 6.4; spec 3.5).

``SoundAdapter`` has the queue of jobs, the job on the ``AudioDevice`` and the events.
A modem's adapter says what a job sounds like and what the sound that arrives means.
The transmit controller has keyed the radio before a job is submitted, so a job is
played at once and reports no PTT event. What takes time is done before the key: the
burst's sound can be made ready with ``prepare`` (decision 0140).
"""

from __future__ import annotations

import asyncio
import contextlib
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import AsyncIterator, Callable
from functools import partial
from typing import Protocol

from pyrsos.link_api import (
    AdapterCapabilities,
    AdapterEvent,
    Clock,
    ErrorCategory,
    Health,
    HealthEvent,
    JobEvent,
    JobState,
    QueueFull,
    TxJob,
)

S = JobState
GOODPUT_OVER_MS = 60_000


class AudioDevice(Protocol):
    """The sound to and from the radio, as an adapter needs it. Its owner calls the
    adapter's ``heard`` with every piece of sound, ``missed`` for sound that was lost
    before it, ``burst_failed`` when what it plays broke off, and ``device_lost`` when
    the device itself fails."""

    @property
    def uncertainty_ms(self) -> int:
        """How far the times it gives may be from the sound at the radio."""

    @property
    def measured(self) -> bool:
        """Whether that uncertainty was measured (spec 3.6)."""

    def play(
        self,
        audio: bytes,
        lead_samples: int,
        started: Callable[[int], None],
        ended: Callable[[int], None],
    ) -> None:
        """Plays ``lead_samples`` of silence and then ``audio``. Calls ``started``
        and ``ended`` with the adapter clock's time of its first and last sample."""

    def stop(self) -> int:
        """Stops playing at once, without a further call to ``started`` or
        ``ended``; returns how many samples of the audio had been played."""


class NoSound(Exception):
    """The modem has no sound for a job."""

    def __init__(self, error: ErrorCategory) -> None:
        super().__init__(error.value)
        self.error = error


class SoundAdapter(ABC):
    """Everything runs on one thread, in calls from its owner and its device."""

    def __init__(
        self,
        clock: Clock,
        device: AudioDevice,
        defer: Callable[[Callable[[], None]], None],
        capabilities: AdapterCapabilities,
        lead_samples: int,
    ) -> None:
        """``defer`` runs a call soon, after the present one has returned: the event
        loop's ``call_soon``, or the simulator's queue. ``lead_samples``: the silence
        before every burst."""
        self.clock = clock
        self.device = device
        self.defer = defer
        self.capabilities = capabilities
        self.listener: Callable[[AdapterEvent], None] | None = None  # instead of events()
        self._lead_samples = lead_samples
        self._is_open = False
        self._closed = False
        self._busy: bool | None = None  # as last reported
        self._next_id = 1
        self._queue: deque[tuple[int, TxJob]] = deque()
        self._prepared: tuple[TxJob, bytes] | None = None  # the sound of the job to come
        self._playing: int | None = None  # the job on the device
        self._delivered: deque[tuple[int, int]] = deque()  # (time, bytes of frames)
        self._pending: deque[AdapterEvent] = deque()
        self._wakeup: asyncio.Event | None = None

    @property
    def busy(self) -> bool:
        """Whether the channel was busy in the last assessment."""
        return self._busy is True

    # ----------------------------------------------------------- of each modem

    @abstractmethod
    def _sound(self, job: TxJob) -> bytes:
        """The burst of a job, which is played next. Raises ``NoSound``."""

    @abstractmethod
    def heard(self, audio: bytes, at_ms: int) -> None:
        """The next piece of sound, without gaps; ``at_ms`` is the clock's time of its
        last sample."""

    @abstractmethod
    def missed(self, samples: int, at_ms: int) -> None:
        """So much sound was lost, the last of it at ``at_ms``."""

    def _sent(self) -> None:  # noqa: B027
        """The burst has been played to its end."""

    def _release(self) -> None:  # noqa: B027
        """Frees what ``open`` took."""

    # ------------------------------------------------------------ the contract

    async def close(self) -> None:
        self._stop()
        waiting, self._queue = self._queue, deque()
        for job_id, _ in waiting:
            self._job(job_id, S.CANCELLED, bytes_on_air=False)
        self._is_open, self._closed = False, True
        self._release()
        self._notify()

    def prepare(self, job: TxJob) -> None:
        """Makes the sound of the job that is submitted next, while the radio is not keyed
        yet: a long burst takes a small computer a while. A job that is not submitted
        after all counts as a burst that was lost on the way. One without a sound fails
        when it is submitted."""
        self._prepared = None
        if self._is_open:
            with contextlib.suppress(NoSound):
                self._prepared = job, self._sound(job)

    async def submit(self, job: TxJob) -> int:
        if not self._is_open:
            raise RuntimeError("the modem is not open")
        if self.queue_depth() >= self.capabilities.max_queue:
            raise QueueFull
        job_id, self._next_id = self._next_id, self._next_id + 1
        self._queue.append((job_id, job))
        self.defer(self._next)  # no event before submit() has returned (Guide 6.4)
        return job_id

    async def cancel(self, job_id: int) -> None:
        """A waiting job is never sent; one on the air falls silent at once."""
        if job_id == self._playing:
            self._stop()
            self.defer(self._next)
            return
        for waiting in self._queue:
            if waiting[0] == job_id:
                self._queue.remove(waiting)
                self._job(job_id, S.CANCELLED, bytes_on_air=False)
                return

    def queue_depth(self) -> int:
        return len(self._queue)

    def events(self) -> AsyncIterator[AdapterEvent]:
        return self._events()

    async def _events(self) -> AsyncIterator[AdapterEvent]:
        while True:
            while self._pending:
                yield self._pending.popleft()
            if self._closed:
                return
            self._wakeup = asyncio.Event()
            await self._wakeup.wait()

    def burst_failed(self) -> None:
        """What the device was playing broke off; the device goes on."""
        job_id, self._playing = self._playing, None
        if job_id is not None:
            self._job(job_id, S.FAILED, error=ErrorCategory.DEVICE)
            self.defer(self._next)

    def device_lost(self) -> None:
        """The sound device failed: every job fails, and nothing works until ``open``."""
        if not self._is_open:
            return
        self._is_open = False
        playing, self._playing = self._playing, None
        failed = ([] if playing is None else [playing]) + [job_id for job_id, _ in self._queue]
        self._queue.clear()
        self._release()
        for job_id in failed:
            self._job(job_id, S.FAILED, error=ErrorCategory.DEVICE)
        self._emit(HealthEvent(Health.FAILED, ErrorCategory.DEVICE))

    # ------------------------------------------------------ the job on the air

    def _next(self) -> None:
        if self._playing is not None or not self._queue:
            return
        job_id, job = self._queue.popleft()
        self._job(job_id, S.ACCEPTED)
        prepared, self._prepared = self._prepared, None
        try:
            audio = prepared[1] if prepared is not None and prepared[0] is job else self._sound(job)
        except NoSound as problem:
            self._job(job_id, S.FAILED, error=problem.error)
            self.defer(self._next)
            return
        self._job(job_id, S.QUEUED)
        self._playing = job_id
        self._report(True, self.clock.monotonic_ms())
        self.device.play(
            audio,
            self._lead_samples,
            partial(self._started, job_id),
            partial(self._ended, job_id),
        )

    def _started(self, job_id: int, at_ms: int) -> None:
        if job_id == self._playing:
            self._job(job_id, S.TX_STARTED, at_ms)

    def _ended(self, job_id: int, at_ms: int) -> None:
        if job_id != self._playing:
            return
        self._playing = None
        self._sent()
        self._job(job_id, S.TX_COMPLETED, at_ms)
        self._job(job_id, S.COMPLETED, at_ms)
        self._next()

    def _stop(self) -> None:
        """Ends the job on the device as cancelled."""
        job_id, self._playing = self._playing, None
        if job_id is not None:
            self._job(job_id, S.CANCELLED, bytes_on_air=self.device.stop() > 0)

    # ------------------------------------------------------------------ events

    def _report(self, busy: bool, at_ms: int) -> None:
        """Every change, and nothing else (spec 3.5 item 6)."""
        if busy != self._busy:
            self._busy = busy
            self._emit(HealthEvent(Health.BUSY if busy else Health.READY, at_ms=at_ms))

    def _goodput(self, now_ms: int) -> float:
        """The bits of Pyrsos frames received in the last minute, for each second."""
        while self._delivered and self._delivered[0][0] <= now_ms - GOODPUT_OVER_MS:
            self._delivered.popleft()
        return sum(size for _, size in self._delivered) * 8_000 / GOODPUT_OVER_MS

    def _job(
        self,
        job_id: int,
        state: JobState,
        at_ms: int | None = None,
        *,
        error: ErrorCategory | None = None,
        bytes_on_air: bool | None = None,
    ) -> None:
        at_ms = self.clock.monotonic_ms() if at_ms is None else at_ms
        self._emit(JobEvent(job_id, state, at_ms, error, bytes_on_air))

    def _emit(self, event: AdapterEvent) -> None:
        if self.listener is not None:
            self.listener(event)
            return
        self._pending.append(event)
        self._notify()

    def _notify(self) -> None:
        if self._wakeup is not None:
            self._wakeup.set()
