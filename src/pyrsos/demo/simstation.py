# SPDX-License-Identifier: AGPL-3.0-or-later
"""A station runtime on a simulated adapter and transmit controller (T3.6, T5.7).

The simulator drives the runtime in virtual time: the station's clock is a
simulated clock, its timers run on the simulation's queue, and its radio is
the simulated adapter keyed through the transmit controller over a simulated
radio. The adapter and controller keep their async contract (Guide 6.4, 6.6);
the simulated adapter and radio never wait, so ``run_now`` completes each call
at once.
It joins the simulator and the gateway's transmit controller, two packages
that do not import each other (Guide 5), so it lives in ``pyrsos.demo``, the
one package allowed above both. The tests and the demo use it.
"""

from __future__ import annotations

import dataclasses
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial

from pyrsos.adapters.sim import profile as sim_profile
from pyrsos.codec.registry import Capability
from pyrsos.gateway.link import fitted
from pyrsos.gateway.txcontrol import (
    DutyCycle,
    Grant,
    SimRadio,
    TxController,
    TxDenied,
    TxPolicy,
    TxRequest,
    run_now,
)
from pyrsos.link_api import (
    AdapterEvent,
    Health,
    HealthEvent,
    JobEvent,
    JobState,
    JobTracker,
    Metrics,
    ProfileRef,
    RxFrame,
    TimingDecl,
    TxJob,
)
from pyrsos.sim.channel import DISCOVERY_HZ
from pyrsos.sim.runner import Simulation
from pyrsos.sim.station import PTT_OFF_MS, PTT_ON_MS, SimAdapter
from pyrsos.transport.halves import HalfHistory, HalfStore
from pyrsos.transport.runtime import RuntimeConfig, StationRuntime
from pyrsos.transport.scheduler import Quality

CHANNEL_PROFILE = 1
# Where the simulated stations start, and the band their transmit controller
# permits: simulation values (decision 0099).
DIAL_HZ = DISCOVERY_HZ
PASSBAND_HZ = (300, 2_800)
BAND_HZ = (7_000_000, 7_200_000)
_TERMINAL = (JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED)


@dataclass
class SimPort:
    """The runtime's radio: one burst at a time, keyed through the controller."""

    adapter: SimAdapter
    controller: TxController
    runtime: StationRuntime | None = None
    tracker: JobTracker = field(init=False)
    _grant: Grant | None = None
    _job: int | None = None
    violations: list[object] = field(default_factory=list)
    drop_rx: Callable[[bytes], bool] | None = None  # a test loses chosen frames on arrival
    # hears what the modem reports with each received frame: (SNR in dB, mode)
    on_link: Callable[[float | None, int], None] | None = None
    degraded: tuple[str, ...] = ()  # what the adapter last said is reduced (DEGRADED)
    dial_hz: int = DIAL_HZ  # where the radio is: the controller checks each burst there
    fail_retune: Callable[[int], bool] | None = None  # a test fails chosen retunes
    # The adapter's Metrics reports, with their age in milliseconds.
    on_metrics: Callable[[Metrics, int], None] | None = None
    _left: bool = False  # the current job's burst completed on the air

    def __post_init__(self) -> None:
        self.tracker = JobTracker(self.adapter.capabilities)
        self.adapter.listener = self.on_event
        self.controller.on_cut = self._cut

    def attached(self) -> None:
        """The runtime is in place: the detector's first word (decision 0078)."""
        self.on_event(self.adapter.assessment())

    def _cut(self) -> None:
        """The controller ended the transmission early: the modem stops as well. The
        job's end is then reported as not sent, whatever the modem says (decisions
        0079, 0119)."""
        if self._job is not None:
            run_now(self.adapter.cancel(self._job))

    @property
    def channel_sensing(self) -> bool:
        return self.adapter.capabilities.channel_sensing

    def passband_hz(self, job: TxJob) -> tuple[int, int]:
        """What the job occupies above the dial, for the controller's check."""
        return PASSBAND_HZ

    def on_air_ms(self, frame: bytes, robust: bool) -> int:
        """PTT on, then the burst (A.2, A.4); in the data mode unless robust."""
        mode = sim_profile.ROBUST_MODE if robust else self.adapter.data_mode
        return PTT_ON_MS + sim_profile.airtime_ms(3 + 2 + len(frame), mode)

    def retune(self, dial_hz: int) -> None:
        """The adapter moves at once and settles (decision 0099); the runtime
        hears of it when settled. A test can fail a retune: the radio stays."""
        sim = self.adapter.sim
        if self.adapter.keyed:  # a burst's PTT-off latency (A.4): retune once unkeyed
            sim.schedule(sim.now_ms + PTT_OFF_MS, partial(self.retune, dial_hz))
            return
        if self.fail_retune is not None and self.fail_retune(dial_hz):
            sim.schedule(sim.now_ms, partial(self._retuned, False))
            return
        self.adapter.retune(dial_hz)
        self.dial_hz = dial_hz
        sim.schedule(sim.now_ms + self.adapter.settle_ms, partial(self._retuned, True))

    def _retuned(self, ok: bool) -> None:
        assert self.runtime is not None
        self.runtime.retuned(ok)

    def fits(self, frames: tuple[bytes, ...], robust: bool) -> bool:
        return self.adapter.fits(TxJob(frames, robust=robust, pollable_last=False))

    def transmit(self, frames: tuple[bytes, ...], robust: bool) -> tuple[str, int | None] | None:
        job = TxJob(frames, robust=robust, pollable_last=False)
        airtime = PTT_ON_MS + self.adapter.airtime_ms(job)
        # A rate burst of the simulated modem may still be on the air ahead of the
        # job (decision 0045): the grant covers it too.
        rate_burst = PTT_ON_MS + sim_profile.airtime_ms(4, sim_profile.ROBUST_MODE) + 20
        request = TxRequest(
            CHANNEL_PROFILE, self.dial_hz, self.passband_hz(job), airtime + rate_burst + 100
        )
        try:
            grant = run_now(self.controller.request(request))
            run_now(grant.__aenter__())
        except TxDenied as denied:
            at = self.controller.retry_at(request) if denied.reason == "duty_cycle" else None
            return denied.reason, None if at is None else self._true_time(at)
        try:
            job_id = run_now(self.adapter.submit(job))
        except Exception:
            # Refused (QueueFull) or failed: no job, so no event will ever end this
            # grant. Release it now; nothing was sent (decision 0079).
            run_now(grant.__aexit__(None, None, None))
            return "adapter_refused", None
        self._grant, self._job, self._left = grant, job_id, False
        violation = self.tracker.submitted(job_id, self.adapter.clock.monotonic_ms())
        if violation is not None:
            self.violations.append(violation)
        return None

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

    def _true_time(self, station_ms: int) -> int:
        # The controller works in the station's clock; the scheduler in true time.
        return self.adapter.sim.now_ms + (station_ms - self.adapter.clock.monotonic_ms())

    def on_event(self, event: AdapterEvent) -> None:
        assert self.runtime is not None
        if isinstance(event, HealthEvent):
            self._health(event)
        elif isinstance(event, Metrics):
            self._metrics(event)
        elif isinstance(event, RxFrame):
            if self.drop_rx is None or not self.drop_rx(event.data):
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
                run_now(grant.__aexit__(None, None, None))
                self.runtime.transmitted(self._sent(event.state, grant))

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


@dataclass
class RuntimeStation:
    runtime: StationRuntime
    adapter: SimAdapter
    controller: TxController
    port: SimPort


def runtime_station(
    sim: Simulation,
    config: RuntimeConfig,
    *,
    offset_ms: int = 0,
    drift_ppm: int = 0,
    duty_fraction: float = 0.5,
    rate_control: bool = False,
    half_store: HalfStore | None = None,
    utc_base_s: int | None = None,
    radio: SimRadio | None = None,
    timing_uncertainty_ms: int = sim_profile.TIMING_UNCERTAINTY_MS,
    rx_late_ms: int = 0,
    link_profiles: tuple[ProfileRef, ...] | None = None,
) -> RuntimeStation:
    """A simulated station running ``StationRuntime``; call ``runtime.start()``.
    ``timing_uncertainty_ms`` and ``rx_late_ms`` set what the adapter declares about
    its timing and a timing error it does not declare (``Simulation.add_station``);
    ``link_profiles``, that it has other link profiles than its own (S04)."""
    name = config.station.callsign
    adapter = sim.add_station(
        name,
        offset_ms=offset_ms,
        drift_ppm=drift_ppm,
        rate_control=rate_control,
        utc_base_s=utc_base_s,
        timing_uncertainty_ms=timing_uncertainty_ms,
        rx_late_ms=rx_late_ms,
    )
    if link_profiles is not None:
        adapter.capabilities = dataclasses.replace(adapter.capabilities, profiles=link_profiles)
    return assemble(
        sim,
        config,
        adapter,
        SimPort,
        duty_fraction=duty_fraction,
        half_store=half_store,
        radio=radio,
    )


def assemble(
    sim: Simulation,
    config: RuntimeConfig,
    adapter: SimAdapter,
    port_type: type[SimPort],
    *,
    duty_fraction: float = 0.5,
    half_store: HalfStore | None = None,
    radio: SimRadio | None = None,
) -> RuntimeStation:
    """The station around ``adapter``: its transmit controller, port and runtime."""
    name = config.station.callsign
    # The link profile, with its frame and burst sizes, is the adapter's (spec 11.1,
    # decisions 0044 and 0117); a station that names another does not start.
    config = fitted(config, adapter.capabilities)
    config, qsy_off = _qsy_within_timing(config, adapter.capabilities.timing)
    policy = TxPolicy(
        frozenset({CHANNEL_PROFILE}),
        {CHANNEL_PROFILE: (BAND_HZ,)},
        DutyCycle(sim_profile.MAX_BURST_MS + 1_000, duty_fraction),
    )
    controller = TxController(
        adapter.clock,
        sim,
        radio or SimRadio(),
        policy,
        channel_sensing=adapter.capabilities.channel_sensing,
    )
    port = port_type(adapter, controller)
    # A simulated station without a store has no earlier life: its history in
    # memory covers all of it. With a store it is a gateway that may have run
    # before, and the store decides (decision 0080).
    halves = HalfHistory(
        adapter.clock.monotonic_ms, adapter.clock.utc_s, half_store, first_run=half_store is None
    )
    rng = random.Random(f"{sim.seed}:{name}")
    runtime = StationRuntime(config, adapter.clock, sim, port, rng, halves)
    port.runtime = runtime
    if qsy_off is not None:
        runtime.log.append((runtime.now(), qsy_off))
    port.attached()
    return RuntimeStation(runtime, adapter, controller, port)


def _qsy_within_timing(
    config: RuntimeConfig, timing: TimingDecl
) -> tuple[RuntimeConfig, str | None]:
    """QSY only on an adapter whose declared timing fits half the relative bound
    each way (decision 0101 point 2): otherwise the station neither offers nor
    accepts it, and says why (Q05, decision 0104)."""
    qsy = config.qsy
    if qsy is None or timing.meets(qsy.relative_timing_bound_ms):
        return config, None
    station = dataclasses.replace(
        config.station, capabilities=config.station.capabilities & ~Capability.QSY
    )
    why = (
        f"QSY off: the adapter declares {timing.tx_uncertainty_ms} ms TX and "
        f"{timing.rx_uncertainty_ms} ms RX uncertainty, over half the "
        f"{qsy.relative_timing_bound_ms} ms bound"
    )
    return dataclasses.replace(config, station=station, qsy=None), why
