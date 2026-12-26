# SPDX-License-Identifier: AGPL-3.0-or-later
"""The timers a station takes from its adapter (decision 0117)."""

import dataclasses

from pyrsos.adapters.sim import profile as sim_profile
from pyrsos.sim import Simulation
from pyrsos.state.records import Rtt
from tests.sim.test_qsy_runtime import QSY, A
from tests.sim.test_runtime_in_simulation import cfg
from tests.sim_runtime import runtime_station


def test_the_timers_are_reckoned_with_the_adapters_airtimes() -> None:
    # Spec 12.3: the transition delay covers every repeat of COMMIT at its airtime. A.4:
    # the first ACK wait is the link profile's.
    config = dataclasses.replace(cfg(A), qsy=QSY)
    simulated = config.for_adapter(sim_profile.capabilities())
    assert simulated.ack_initial_ms == 6_000 and simulated.qsy == QSY
    slower = dataclasses.replace(
        sim_profile.capabilities(), ack_initial_ms=10_000, robust_burst_ms=3_460
    )
    used = config.for_adapter(slower)
    assert used.ack_initial_ms == 10_000 and used.qsy is not None
    assert used.qsy.commit_airtime_ms == 3_460
    assert (simulated.poll_floor_ms, used.poll_floor_ms) == (4_000, 4_960)  # A.4
    each = QSY.response_wait_ms + 3_460
    assert used.qsy.delay_ms >= QSY.commit_retries * each + 3_460 + QSY.retune_margin_ms
    assert config.for_adapter(slower).context.mtu == slower.mtu
    assert cfg(A).for_adapter(slower).qsy is None  # a station that offers no QSY


def test_the_station_follows_a_link_that_changes() -> None:
    # Decision 0137: on a narrow channel bursts last longer and fragments are shorter.
    normal = sim_profile.capabilities()
    narrow = dataclasses.replace(normal, robust_burst_ms=5_440, fragment_max=103)
    sim = Simulation(0)
    runtime = runtime_station(sim, cfg(A)).runtime
    runtime.link_changed(narrow)
    assert (runtime.cfg.fragment_max, runtime.cfg.poll_floor_ms) == (103, 6_940)
    runtime.link_changed(normal)
    assert (runtime.cfg.fragment_max, runtime.cfg.poll_floor_ms) == (None, 4_000)


def test_the_first_ack_wait_lasts_until_a_round_trip_is_measured() -> None:
    first = Rtt(initial_ms=10_000)
    assert first.timeout_ms() == 10_000 and first.timed_out().timeout_ms() == 20_000
    assert first.sample(5_000).timeout_ms() == 15_000  # 5 s and four times 2.5 s
