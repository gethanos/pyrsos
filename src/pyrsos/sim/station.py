# SPDX-License-Identifier: AGPL-3.0-or-later
"""A simulated station's Pyrsos-SIM adapter on the simulator's channel (T2.5).

It sends one burst per job, in order and one at a time, with the half-duplex
timing of spec Appendix A.4 and the airtime of A.2: PTT on, 50 ms latency,
the burst on air, then 20 ms PTT-off latency before the next one. Bursts go
through the channel models (T2.4). An arrival the station misses because it
was transmitting is lost, never delivered later. Every frame sent, received
or missed is written to the simulation's capture with the station's clock.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncIterator, Callable
from functools import partial
from typing import TYPE_CHECKING

from pyrsos.adapters.sim import profile as sim_profile
from pyrsos.adapters.sim.burst import (
    BurstError,
    BurstType,
    DataBurst,
    RateBurst,
    decode_burst,
    encode_burst,
)
from pyrsos.adapters.sim.rate import RateControl, decodable
from pyrsos.link_api import (
    AdapterCapabilities,
    AdapterEvent,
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
from pyrsos.sim.channel import Delivery, Fate
from pyrsos.sim.clock import StationClock

if TYPE_CHECKING:
    from pyrsos.sim.runner import Simulation

S = JobState
PTT_ON_MS = 50  # A.4
PTT_OFF_MS = 20  # A.4
# For RATE_ACCEPT and the first burst before asking again: a burst already on the
# air, of up to 10 s (A.1), may have to end first.
RATE_WAIT_MS = 15_000


class SimAdapter:
    """A ``ModemAdapter`` whose bursts travel through the simulated channel."""

    def __init__(
        self,
        sim: Simulation,
        name: str,
        clock: StationClock,
        capabilities: AdapterCapabilities,
        data_mode: int,
        settle_ms: int = 500,
    ) -> None:
        self.sim = sim
        self.name = name
        self.clock = clock
        self.capabilities = capabilities
        self.data_mode = data_mode
        self.settle_ms = settle_ms  # after a retune (decision 0099)
        self.rx_late_ms = 0  # an undeclared timing error on received frames (Q04)
        self.closed = False
        self._next_id = 1
        self._queue: deque[tuple[int, TxJob]] = deque()
        self._busy = False
        self._pending: deque[AdapterEvent] = deque()
        self._wakeup: asyncio.Event | None = None
        # Set by a synchronous consumer such as the station runtime in simulation:
        # every event goes to it at once instead of the queue.
        self.listener: Callable[[AdapterEvent], None] | None = None
        self._sensed: set[Delivery] = set()  # arriving now on this dial, for the busy detector
        self.rate = RateControl()  # Pyrsos-SIM receiver-driven rate control (A.5)
        # Off unless a run turns it on: rate bursts carry no addresses, so A.5
        # serves a two-station link; several links per station are M6's (0045).
        self.rate_control = False
        self._link_out: deque[RateBurst] = deque()

    # ------------------------------------------------------------ the contract

    async def open(self, profile: ProfileRef) -> AdapterCapabilities:
        ok = profile in self.capabilities.profiles
        self._emit(self.assessment() if ok else HealthEvent(Health.FAILED, ErrorCategory.CONFIG))
        return self.capabilities

    async def close(self) -> None:
        self.closed = True
        self._notify()

    async def submit(self, job: TxJob) -> int:
        if self.queue_depth() >= self.capabilities.max_queue:
            raise QueueFull
        job_id, self._next_id = self._next_id, self._next_id + 1
        self._queue.append((job_id, job))
        self.sim.schedule(self.sim.now_ms, self._next)  # after submit() returns (Guide 6.4)
        return job_id

    async def cancel(self, job_id: int) -> None:
        """Cancels a job still waiting; one already keyed runs to its end."""
        for entry in self._queue:
            if entry[0] == job_id:
                self._queue.remove(entry)
                self._job(job_id, S.CANCELLED, bytes_on_air=False)
                return

    def fits(self, job: TxJob) -> bool:
        try:
            encode_burst(DataBurst(self._mode(job), job.frames))
        except BurstError:
            return False
        return True

    def airtime_ms(self, job: TxJob) -> int:
        """How long the job's burst lasts in the mode it would go in now (A.2, A.3)."""
        size = 3 + sum(2 + len(frame) for frame in job.frames)
        return sim_profile.airtime_ms(size, self._mode(job))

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

    def drain(self) -> list[AdapterEvent]:
        out = list(self._pending)
        self._pending.clear()
        return out

    # ------------------------------------------------------------ transmitting

    def _mode(self, job: TxJob) -> int:
        if job.robust:
            return self.capabilities.robust_mode
        return self.rate.data_mode() if self.rate_control else self.data_mode

    def _next(self) -> None:
        if self._busy:
            return
        if self._link_out:  # the link profile's own bursts go first, in mode 0 (A.5)
            self._send_link(self._link_out.popleft())
            return
        if not self._queue:
            return
        job_id, job = self._queue.popleft()
        mode = self._mode(job)
        if not job.robust:
            self.rate.data_sent(mode)
        self._job(job_id, S.ACCEPTED)
        try:
            burst = encode_burst(DataBurst(mode, job.frames))
        except BurstError:
            self._job(job_id, S.FAILED, error=ErrorCategory.CONFIG)
            self.sim.schedule(self.sim.now_ms, self._next)
            return
        self._busy = True
        self._job(job_id, S.QUEUED)
        self._job(job_id, S.PTT_ON)
        start = self.sim.now_ms + PTT_ON_MS
        end = start + sim_profile.airtime_ms(len(burst), mode)
        self.sim.schedule(start, partial(self._on_air, job_id, job, burst, mode, start, end))

    def _on_air(
        self, job_id: int, job: TxJob, burst: bytes, mode: int, start: int, end: int
    ) -> None:
        self._job(job_id, S.TX_STARTED)
        for frame in job.frames:
            self._record("tx", frame, mode)
        for delivery in self.sim.channel.transmit(self.name, burst, start, end):
            receiver = self.sim.stations[delivery.dst]
            self.sim.schedule(delivery.start_ms, partial(receiver._carrier, delivery, True))
            self.sim.schedule(delivery.end_ms, partial(receiver._carrier, delivery, False))
            self.sim.schedule(delivery.end_ms, partial(receiver._arrive, delivery))
        self.sim.schedule(end, partial(self._tx_done, job_id))

    def _tx_done(self, job_id: int) -> None:
        self._job(job_id, S.TX_COMPLETED)
        self._job(job_id, S.COMPLETED)
        self.sim.schedule(self.sim.now_ms + PTT_OFF_MS, self._unkeyed)

    def _unkeyed(self) -> None:
        self._busy = False
        self._next()

    # ------------------------------------------------------- rate control (A.5)

    def _send_link(self, rate: RateBurst) -> None:
        """A rate burst of the link profile, in mode 0. It is keyed by the simulated
        modem itself; a real adapter's own bursts go through the transmit
        controller (decision 0045)."""
        burst = encode_burst(rate)
        self._busy = True
        start = self.sim.now_ms + PTT_ON_MS
        end = start + sim_profile.airtime_ms(len(burst), sim_profile.ROBUST_MODE)
        self.rate.log.append(f"sent {rate.type.name} {rate.transaction} mode {rate.requested_mode}")

        def on_air() -> None:
            for delivery in self.sim.channel.transmit(self.name, burst, start, end):
                receiver = self.sim.stations[delivery.dst]
                self.sim.schedule(delivery.start_ms, partial(receiver._carrier, delivery, True))
                self.sim.schedule(delivery.end_ms, partial(receiver._carrier, delivery, False))
                self.sim.schedule(delivery.end_ms, partial(receiver._arrive, delivery))
            self.sim.schedule(end + PTT_OFF_MS, self._unkeyed)

        self.sim.schedule(start, on_air)

    def _queue_link(self, rate: RateBurst | None) -> None:
        if rate is None:
            return
        self._link_out.append(rate)
        if rate.type is BurstType.RATE_REQUEST:
            self.sim.schedule(self.sim.now_ms + RATE_WAIT_MS, self._rate_due)
        self.sim.schedule(self.sim.now_ms, self._next)

    def _rate_due(self) -> None:
        self._queue_link(self.rate.request_due())

    def _rate_burst(self, burst: RateBurst) -> None:
        if burst.type is BurstType.RATE_REQUEST:
            self._queue_link(self.rate.on_request(burst))
        elif burst.type is BurstType.RATE_ACCEPT:
            self.rate.on_accept(burst)
        else:
            self.rate.on_confirm(burst)

    # -------------------------------------------------------------- retuning

    @property
    def keyed(self) -> bool:
        """PTT is on: from a burst's PTT-on to its PTT-off latency's end (A.4)."""
        return self._busy

    def retune(self, dial_hz: int) -> None:
        """Moves the station to ``dial_hz`` now; it hears nothing and must not
        transmit until it has settled ``settle_ms`` later (decision 0099)."""
        self.sim.channel.tune(self.name, dial_hz, self.sim.now_ms, self.settle_ms)
        self._sensed.clear()
        self.sim.capture.add(
            t=self.sim.now_ms,
            station=self.name,
            clock=self.clock.monotonic_ms(),
            dir="tune",
            dial=dial_hz,
            settle_ms=self.settle_ms,
        )
        self.sim.schedule(self.sim.now_ms + self.settle_ms, self._settled)

    def _settled(self) -> None:
        if not self.closed:
            self._emit(self.assessment())

    # --------------------------------------------------------------- receiving

    def _carrier(self, delivery: Delivery, starts: bool) -> None:
        """The busy detector (spec 3.5 item 6): ``busy`` while at least one burst
        arrives on this station's dial, ``ready`` when the last one ends. A burst
        the channel lost, for example on a path this station cannot hear, is never
        sensed (decision 0031); one on another frequency neither (decision 0099)."""
        if self.closed:
            return
        before = bool(self._sensed)
        if not starts:
            self._sensed.discard(delivery)
        elif self.sim.channel.dial_at(self.name, self.sim.now_ms) == delivery.dial_hz:
            self._sensed.add(delivery)
        if before != bool(self._sensed):  # the channel changed
            self._emit(self.assessment())

    def assessment(self) -> HealthEvent:
        """The busy detector's assessment now, stamped with its time (spec 3.5
        item 6): BUSY while a burst arrives, READY otherwise. It reports every
        change, so the latest one holds until the next (decision 0078)."""
        health = Health.BUSY if self._sensed else Health.READY
        return HealthEvent(health, at_ms=self.clock.monotonic_ms())

    def _arrive(self, delivery: Delivery) -> None:
        if self.closed:
            return
        reception = self.sim.channel.reception(delivery)
        if reception.fate is Fate.OFF_FREQUENCY:
            return  # never on this station's dial: it does not exist here (decision 0099)
        try:
            burst = decode_burst(delivery.burst)
        except BurstError:
            self._emit(RxFailure(None, self.clock.monotonic_ms()))
            return
        heard = reception.fate is Fate.HEARD
        if reception.fate is Fate.COLLIDED:
            # Lost to overlapping arrivals: sensed, not decoded (decision 0097).
            if isinstance(burst, DataBurst):
                for frame in burst.frames:
                    self._record("collided", frame, burst.mode, delivery.src, reception.lost_to)
            self._emit(RxFailure(None, self.clock.monotonic_ms()))
            return
        if isinstance(burst, RateBurst):
            if heard and self.rate_control:
                self._rate_burst(burst)
            return
        if heard and not decodable(burst.mode, delivery.snr_db):
            # Too fast for this SNR: sensed, not decoded (A.2, A.5).
            self._emit(RxFailure(burst.mode, self.clock.monotonic_ms()))
            if self.rate_control:
                self._queue_link(self.rate.undecodable())
            return
        if heard and self.rate_control:
            self._queue_link(self.rate.data_received(burst.mode, delivery.snr_db, self.sim.now_ms))
        for frame in burst.frames:
            self._record("rx" if heard else "deaf", frame, burst.mode, delivery.src)
            if heard:
                self._report(frame, burst.mode, delivery.snr_db)

    def _report(self, frame: bytes, mode: int, snr_db: float) -> None:
        """A decoded frame, reported at RX completion, or ``rx_late_ms`` later."""
        if not self.rx_late_ms:
            self._emit(RxFrame(frame, mode, self.clock.monotonic_ms(), snr_db))
            return

        def late() -> None:
            if not self.closed:
                self._emit(RxFrame(frame, mode, self.clock.monotonic_ms(), snr_db))

        self.sim.schedule(self.sim.now_ms + self.rx_late_ms, late)

    # ----------------------------------------------------------------- helpers

    def _job(
        self,
        job_id: int,
        state: JobState,
        *,
        error: ErrorCategory | None = None,
        bytes_on_air: bool | None = None,
    ) -> None:
        self._emit(JobEvent(job_id, state, self.clock.monotonic_ms(), error, bytes_on_air))

    def _record(
        self,
        direction: str,
        frame: bytes,
        mode: int,
        peer: str | None = None,
        lost_to: tuple[str, ...] = (),
    ) -> None:
        record: dict[str, object] = {
            "t": self.sim.now_ms,
            "station": self.name,
            "clock": self.clock.monotonic_ms(),
            "dir": direction,
            "mode": mode,
            "frame": frame.hex().upper(),
        }
        if peer is not None:
            record["from"] = peer
        if lost_to:
            record["with"] = list(lost_to)
        self.sim.capture.add(**record)

    def _emit(self, event: AdapterEvent) -> None:
        if self.listener is not None:
            self.listener(event)
            return
        self._pending.append(event)
        self._notify()

    def _notify(self) -> None:
        if self._wakeup is not None:
            self._wakeup.set()


if TYPE_CHECKING:

    def _conforms(adapter: SimAdapter) -> ModemAdapter:
        return adapter  # mypy proves the simulated adapter implements Guide 6.4
