# SPDX-License-Identifier: AGPL-3.0-or-later
"""What joins a station's runtime, its transmit controller and its modem (T7.8;
decision 0119).

``StationPort`` is the runtime's radio (``RadioPort``): it sends one burst at a time,
keyed through the transmit controller, tells the runtime how it ended, and passes
on what the modem hears and says of itself. It is the same over a simulated modem
and a real one: the controller's ``spawn`` completes the work at once in the
simulator, and runs it on the event loop on a real radio, where keying takes time.
What depends on the modem and the radio, such as how long a burst keeps the
radio, its subclasses say.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from pyrsos.codec.clock import Clock
from pyrsos.gateway.txcontrol import Grant, TxController, TxDenied, TxRequest, run_now
from pyrsos.link_api import (
    AdapterCapabilities,
    AdapterEvent,
    Health,
    HealthEvent,
    JobEvent,
    JobState,
    JobTracker,
    Metrics,
    ModemAdapter,
    RxFrame,
    TxJob,
)
from pyrsos.transport.runtime import StationRuntime
from pyrsos.transport.scheduler import Quality

_TERMINAL = (JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED)


class PortModem(ModemAdapter, Protocol):
    """A modem adapter that hands each event over at once."""

    listener: Callable[[AdapterEvent], None] | None

    @property
    def capabilities(self) -> AdapterCapabilities: ...
    @property
    def clock(self) -> Clock: ...


@dataclass
class StationPort:
    """The runtime's radio: one burst at a time, keyed through the controller."""

    adapter: PortModem
    controller: TxController
    runtime: StationRuntime | None = None
    tracker: JobTracker = field(init=False)
    _grant: Grant | None = None
    _job: int | None = None
    violations: list[object] = field(default_factory=list)
    # hears what the modem reports with each received frame: (SNR in dB, mode)
    on_link: Callable[[float | None, int], None] | None = None
    degraded: tuple[str, ...] = ()  # what the adapter last said is reduced (DEGRADED)
    channel_profile: int = 0  # what the operator authorized the station's bursts under
    dial_hz: int = 0  # where the radio is: the controller checks each burst there
    # The dial is not where the station works (decision 0119): nothing is sent, and what
    # is heard is another frequency's.
    paused: bool = False
    # The adapter's Metrics reports, with their age in milliseconds.
    on_metrics: Callable[[Metrics, int], None] | None = None
    _left: bool = False  # the current job's burst completed on the air
    _starting: bool = False  # inside ``transmit``, which can still refuse
    _refused: tuple[str, int | None] | None = None

    def __post_init__(self) -> None:
        self.tracker = JobTracker(self.adapter.capabilities)
        self.adapter.listener = self.on_event
        self.controller.on_cut = self._cut

    # ------------------------------------------- the modem's and the radio's own

    def passband_hz(self, job: TxJob) -> tuple[int, int]:
        """What the job occupies above the dial, for the controller's check."""
        raise NotImplementedError

    def reserved_ms(self, job: TxJob) -> int:
        """The longest the job may keep the radio keyed: the watchdog ends it there."""
        raise NotImplementedError

    def on_air_ms(self, frame: bytes, robust: bool) -> int:
        raise NotImplementedError

    def retune(self, dial_hz: int) -> None:
        raise NotImplementedError

    def scheduler_time(self, station_ms: int) -> int:
        """The runtime's scheduler's time at ``station_ms`` of the station's clock."""
        return station_ms

    # ---------------------------------------------------------------- the runtime's

    @property
    def channel_sensing(self) -> bool:
        return self.adapter.capabilities.channel_sensing

    def fits(self, frames: tuple[bytes, ...], robust: bool) -> bool:
        return self.adapter.fits(TxJob(frames, robust=robust, pollable_last=False))

    def _retuned(self, ok: bool) -> None:
        assert self.runtime is not None
        self.runtime.retuned(ok)

    def _cut(self) -> None:
        """The controller ended the transmission early: the modem stops as well. The
        job's end is then reported as not sent, whatever the modem says (decisions
        0079, 0119)."""
        if self._job is not None:
            run_now(self.adapter.cancel(self._job))

    def transmit(self, frames: tuple[bytes, ...], robust: bool) -> tuple[str, int | None] | None:
        if self.paused:
            return "paused", None
        job = TxJob(frames, robust=robust, pollable_last=False)
        request = TxRequest(
            self.channel_profile, self.dial_hz, self.passband_hz(job), self.reserved_ms(job)
        )
        try:
            grant = run_now(self.controller.request(request))
        except TxDenied as denied:
            return self._refusal(request, denied)
        self._refused, self._starting = None, True
        self.controller.spawn(self._send(job, request, grant))
        self._starting = False
        return self._refused

    def _refusal(self, request: TxRequest, denied: TxDenied) -> tuple[str, int | None]:
        at = self.controller.retry_at(request) if denied.reason == "duty_cycle" else None
        return denied.reason, None if at is None else self.scheduler_time(at)

    async def _send(self, job: TxJob, request: TxRequest, grant: Grant) -> None:
        """Keys the radio and gives the modem the job. A radio that takes time answers
        after ``transmit`` has returned; a refusal then goes to the runtime's
        ``not_keyed`` (decision 0122), and is the answer of ``transmit`` otherwise."""
        try:
            await grant.__aenter__()
        except TxDenied as denied:
            self._not_keyed(*self._refusal(request, denied))
            return
        try:
            job_id = await self.adapter.submit(job)
        except Exception:
            # Refused (QueueFull) or failed: no job, so no event will ever end this
            # grant. Release it now; nothing was sent (decision 0079).
            await grant.__aexit__(None, None, None)
            if self._starting:
                self._refused = "adapter_refused", None
            elif self.runtime is not None:
                # Once the radio was keyed for it, a burst the modem keeps refusing must
                # come to an end: it counts as failed, which has a limit (decision 0035).
                self.runtime.transmitted(False)
            return
        self._grant, self._job, self._left = grant, job_id, False
        violation = self.tracker.submitted(job_id, self.adapter.clock.monotonic_ms())
        if violation is not None:
            self.violations.append(violation)

    def _not_keyed(self, reason: str, retry_at: int | None) -> None:
        if self._starting:
            self._refused = reason, retry_at
        elif self.runtime is not None:
            self.runtime.not_keyed(reason, retry_at)

    def _metrics(self, m: Metrics) -> None:
        """An adapter's Metrics report (spec 11.6; decision 0078): its quality class
        drives the scheduler, and the whole report goes to the gateway."""
        assert self.runtime is not None
        if m.quality is not None:
            self.runtime.set_link_quality(Quality(m.quality))
        if self.on_metrics is not None:
            # Both times are the adapter's clock, so the age is exact (decision 0081).
            age = max(0, self.adapter.clock.monotonic_ms() - m.at_ms)
            self.on_metrics(m, age)

    def _health(self, event: HealthEvent) -> None:
        """Adapter health (spec 3.5 item 6, 13.3; decision 0071). BUSY and READY are
        also the busy detector. DEGRADED keeps the station working and records what
        is reduced; it grants nothing: the channel-access rules still treat a missing
        or stale assessment as unknown. RESTARTING and FAILED abort any transmission
        and stop new ones until READY."""
        assert self.runtime is not None
        if event.health in (Health.BUSY, Health.READY):
            assert event.at_ms is not None  # HealthEvent requires it
            self.degraded = ()
            self.controller.adapter_ready()
            self.controller.channel_assessed(event.health is Health.BUSY, event.at_ms)
            self.runtime.channel_busy(event.health is Health.BUSY, event.at_ms)
        elif event.health is Health.DEGRADED:
            self.degraded = event.degraded
        else:  # RESTARTING, FAILED: nothing it said about the channel holds now
            self.controller.adapter_fault(event.health.value)
            self.controller.channel_assessed(None, None)
            self.runtime.channel_unknown()

    def on_event(self, event: AdapterEvent) -> None:
        assert self.runtime is not None
        if isinstance(event, HealthEvent):
            self._health(event)
        elif isinstance(event, Metrics):
            self._metrics(event)
        elif isinstance(event, RxFrame):
            if self.paused:
                return
            if self.on_link is not None:
                self.on_link(event.snr_db, event.mode)
            self.runtime.receive(event.data, event.snr_db, event.mode, event.at_ms)
        elif isinstance(event, JobEvent) and event.job_id == self._job:
            violation = self.tracker.observe(event)
            if violation is not None:
                self.violations.append(violation)
            grant = self._grant
            assert grant is not None
            if event.state is JobState.TX_COMPLETED and not grant.cut:
                self._left = True  # the whole burst went on the air under the grant
            if event.state in _TERMINAL:
                self._grant, self._job = None, None
                sent = self._sent(event.state, grant)
                if not sent:  # it failed or broke off: an early end like any other
                    self.controller.cut(grant, f"job {event.state.value}")
                # PTT first. The runtime hears of the end as soon as the radio is being
                # unkeyed, not after its readback: its waits run from the burst's end.
                self.controller.spawn(grant.__aexit__(None, None, None))
                self.controller.spawn(self._report(sent))

    async def _report(self, sent: bool) -> None:
        assert self.runtime is not None
        self.runtime.transmitted(sent)

    def _sent(self, state: JobState, grant: Grant) -> bool:
        """Whether a finished job's frame counts as sent (decision 0079). A burst
        that completed on the air before PTT dropped was sent, even if the job
        failed after it (a link-ARQ step, say): the peer may have it, and the
        protocol's own acknowledgements settle the rest. A burst the controller cut
        was not, whatever the adapter reports afterwards: the controller could no
        longer vouch for it, so it goes again and the peer's duplicate handling
        covers a copy that did arrive."""
        if self._left:
            return True
        return state is JobState.COMPLETED and not grant.cut
