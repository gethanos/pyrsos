# SPDX-License-Identifier: AGPL-3.0-or-later
"""Replaying a capture into a station (Guide 2: captures reproduce bugs; T2.5).

``ReplayAdapter`` plays back what one station received in a capture, as the
same ``RxFrame`` events with the same clock times and modes, without the
channel or its randomness. A field capture, which has only station clocks,
replays the same way. Frames the station missed while transmitting are not
replayed, because it never heard them. Jobs submitted to it are recorded,
and ``complete_sent`` reports them sent, so a transport under test can run
against it.
"""

from __future__ import annotations

from collections import deque
from collections.abc import AsyncIterator, Iterator
from typing import TYPE_CHECKING

from pyrsos.adapters.sim import profile as sim_profile
from pyrsos.link_api import (
    AdapterCapabilities,
    AdapterEvent,
    Health,
    HealthEvent,
    JobEvent,
    JobState,
    ModemAdapter,
    ProfileRef,
    RxFrame,
    TxJob,
)
from pyrsos.sim.capture import Capture

S = JobState
_SENT = (S.ACCEPTED, S.QUEUED, S.PTT_ON, S.TX_STARTED, S.TX_COMPLETED, S.COMPLETED)


def received(capture: Capture, station: str) -> list[RxFrame]:
    """The frames ``station`` heard in ``capture``, in order."""
    return [
        RxFrame(bytes.fromhex(r["frame"]), r["mode"], r["clock"], None)
        for r in capture.for_station(station)
        if r["dir"] == "rx"
    ]


class ReplayAdapter:
    """A ``ModemAdapter`` that replays one station's received frames."""

    def __init__(
        self, capture: Capture, station: str, capabilities: AdapterCapabilities | None = None
    ) -> None:
        self.capabilities = capabilities or sim_profile.capabilities()
        self.sent: list[TxJob] = []
        self._frames: Iterator[RxFrame] = iter(received(capture, station))
        self._pending: deque[AdapterEvent] = deque()
        self._now = 0
        self._next_id = 1
        self._unreported: list[int] = []

    async def open(self, profile: ProfileRef) -> AdapterCapabilities:
        self._pending.append(HealthEvent(Health.READY, at_ms=self._now))
        return self.capabilities

    async def close(self) -> None:
        self._frames = iter(())

    async def submit(self, job: TxJob) -> int:
        job_id, self._next_id = self._next_id, self._next_id + 1
        self.sent.append(job)
        self._unreported.append(job_id)
        return job_id

    def complete_sent(self) -> None:
        """Reports every submitted job not yet reported as sent, at the time of
        the last replayed frame. Kept explicit so the test decides when."""
        for job_id in self._unreported:
            for state in _SENT:
                self._pending.append(JobEvent(job_id, state, self._now))
        self._unreported.clear()

    async def cancel(self, job_id: int) -> None:
        return None

    def fits(self, job: TxJob) -> bool:
        return len(job.frames) <= self.capabilities.frames_per_burst

    def queue_depth(self) -> int:
        return 0

    def step(self) -> RxFrame | None:
        """Replays the next received frame; None at the end of the capture."""
        frame = next(self._frames, None)
        if frame is not None:
            self._now = frame.at_ms
            self._pending.append(frame)
        return frame

    def drain(self) -> list[AdapterEvent]:
        out = list(self._pending)
        self._pending.clear()
        return out

    def events(self) -> AsyncIterator[AdapterEvent]:
        return self._events()

    async def _events(self) -> AsyncIterator[AdapterEvent]:
        while self._pending or self.step() is not None:
            yield self._pending.popleft()


if TYPE_CHECKING:

    def _conforms(adapter: ReplayAdapter) -> ModemAdapter:
        return adapter
