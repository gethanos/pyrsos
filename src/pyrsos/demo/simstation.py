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
from dataclasses import dataclass
from functools import partial

from pyrsos.adapters.sim import profile as sim_profile
from pyrsos.codec.registry import Capability
from pyrsos.gateway.link import fitted
from pyrsos.gateway.stationport import StationPort
from pyrsos.gateway.txcontrol import (
    DutyCycle,
    SimRadio,
    TxController,
    TxPolicy,
)
from pyrsos.link_api import (
    AdapterEvent,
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

CHANNEL_PROFILE = 1
# Where the simulated stations start, and the band their transmit controller
# permits: simulation values (decision 0099).
DIAL_HZ = DISCOVERY_HZ
PASSBAND_HZ = (300, 2_800)
BAND_HZ = (7_000_000, 7_200_000)


@dataclass
class SimPort(StationPort):
    """The station's port over the simulated modem, in the simulator's time."""

    adapter: SimAdapter
    channel_profile: int = CHANNEL_PROFILE
    dial_hz: int = DIAL_HZ
    drop_rx: Callable[[bytes], bool] | None = None  # a test loses chosen frames on arrival
    fail_retune: Callable[[int], bool] | None = None  # a test fails chosen retunes

    def attached(self) -> None:
        """The runtime is in place: the detector's first word (decision 0078)."""
        self.on_event(self.adapter.assessment())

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

    def reserved_ms(self, job: TxJob) -> int:
        # A rate burst of the simulated modem may still be on the air ahead of the
        # job (decision 0045): the grant covers it too.
        rate_burst = PTT_ON_MS + sim_profile.airtime_ms(4, sim_profile.ROBUST_MODE) + 20
        return PTT_ON_MS + self.adapter.airtime_ms(job) + rate_burst + 100

    def scheduler_time(self, station_ms: int) -> int:
        # The controller works in the station's clock; the scheduler in true time.
        return self.adapter.sim.now_ms + (station_ms - self.adapter.clock.monotonic_ms())

    def on_event(self, event: AdapterEvent) -> None:
        lost = self.drop_rx is not None and isinstance(event, RxFrame) and self.drop_rx(event.data)
        if not lost:
            super().on_event(event)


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
