# SPDX-License-Identifier: AGPL-3.0-or-later
"""The simulated station with the real modem in it (T7.6; decision 0117), and what a
station takes from its adapter."""

import dataclasses

import pytest

pytest.importorskip("numpy")

from pyrsos.adapters.datac import profile as datac
from pyrsos.codec.registry import Capability
from pyrsos.codec.tlv import LinkProfiles
from pyrsos.demo.modemstation import bench_of, modem_station
from pyrsos.demo.simstation import CHANNEL_PROFILE, DIAL_HZ, runtime_station
from pyrsos.sim import PathModel, Simulation
from pyrsos.state import BeaconConfig, BeaconState
from tests.codec2 import needs_codec2
from tests.sim.test_qsy_runtime import QSY
from tests.sim.test_runtime_in_simulation import SIM, A, B, cfg
from tests.sim_runtime import for_the_modem

pytestmark = needs_codec2


def test_the_timers_are_reckoned_with_the_adapters_airtimes() -> None:
    # Spec 12.3: the transition delay covers every repeat of COMMIT at its airtime. A.4:
    # the first ACK wait is the link profile's.
    sim = Simulation(1)
    config = dataclasses.replace(cfg(A), qsy=QSY)
    station = modem_station(sim, for_the_modem(config))
    used = station.runtime.cfg
    assert used.ack_initial_ms == 10_000 and used.qsy is not None
    burst = datac.PTT_ON_MS + datac.MODES[datac.ROBUST_MODE].burst_ms
    assert used.qsy.commit_airtime_ms == burst > 3_000
    assert used.qsy.delay_ms >= QSY.commit_retries * (QSY.response_wait_ms + burst) + burst


def test_only_the_modes_that_fit_the_stations_channel_are_used() -> None:
    sim = Simulation(1)
    station = modem_station(sim, for_the_modem(cfg(A)))
    port = station.port
    assert station.adapter.rate._permitted == frozenset(datac.LADDER)  # type: ignore[attr-defined]
    low, high = datac.MODES[datac.ROBUST_MODE].audio_hz
    narrow = {CHANNEL_PROFILE: ((DIAL_HZ + low, DIAL_HZ + high),)}
    port.controller.policy = dataclasses.replace(port.controller.policy, bands_hz=narrow)
    port.attached()
    assert station.adapter.rate._permitted == {datac.ROBUST_MODE}  # type: ignore[attr-defined]


def test_the_channel_of_the_simulator_decides_what_is_heard() -> None:
    sim = Simulation(1, PathModel(loss=0.0, snr_db=8.0))
    a, b = modem_station(sim, for_the_modem(cfg(A))), modem_station(sim, for_the_modem(cfg(B)))
    heard: list[tuple[float | None, int]] = []
    b.port.on_link = lambda snr_db, mode: heard.append((snr_db, mode))
    a.runtime.start()
    sim.run(until_ms=5_000)
    frame = b"a frame of somebody else"
    bench = bench_of(sim)
    bench.listen_for(A, 60_000)

    def send() -> None:
        assert a.port.transmit((frame,), True) is None
        sim.run(until_ms=sim.now_ms + 8_000)

    send()
    assert len(heard) == 1  # once, though it is nothing for B's runtime
    b.port.retune(DIAL_HZ + 50_000)
    sim.run(until_ms=sim.now_ms + 1_000)
    send()
    assert len(heard) == 1  # on another frequency
    b.port.retune(DIAL_HZ)
    sim.run(until_ms=sim.now_ms + 1_000)
    send()
    assert len(heard) == 2


@needs_codec2
def test_a_station_hears_an_empty_channel_until_its_modem_finds_it_clear() -> None:
    # Noise can count as a signal for a moment (decision 0113). Where that was the last
    # sound of a station it found the channel busy for ten minutes (Q04, seed 2).
    sim = Simulation(1)
    station = modem_station(sim, for_the_modem(cfg(A)))
    sim.run(until_ms=60_000)  # the channel is empty and no longer played
    modem = station.port.adapter
    assert not modem.busy
    modem._report(True, sim.now_ms)
    sim.run(until_ms=65_000)
    assert not modem.busy


def test_beacons_are_reckoned_with_their_airtime_on_the_link_profile() -> None:
    # Spec 6.2: T_b is measured on the link profile (decision 0129).
    beacon = BeaconConfig(A, Capability.DATAGRAM, 7, (LinkProfiles((SIM,)),))
    config = dataclasses.replace(cfg(A), beacon=beacon)
    burst = datac.PTT_ON_MS + datac.MODES[4].burst_ms  # which this beacon fits (decision 0136)
    for station, airtime in (
        (runtime_station(Simulation(1), config), 2_000),  # spec 16.1, and a beacon is shorter
        (modem_station(Simulation(1), for_the_modem(config)), burst),
    ):
        machine = station.runtime._beacon_machine
        assert machine is not None and machine.config.airtime_ms == airtime
        assert machine.interval_ms(BeaconState(stations=10)) == 10 * airtime * 20  # 5 %
