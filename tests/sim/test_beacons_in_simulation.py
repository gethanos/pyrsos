# SPDX-License-Identifier: AGPL-3.0-or-later
"""Beacon intervals and occupancy in simulation (spec 6.2; T3.2 done-when)."""

import statistics

import pytest

from pyrsos.adapters.sim import profile
from pyrsos.codec import Beacon, DiscoveryHeader, Frame, ProfileRef, encode_frame
from pyrsos.codec.registry import Capability, FrameType
from pyrsos.codec.tlv import LinkProfiles
from pyrsos.sim import Simulation
from pyrsos.state import (
    BeaconConfig,
    BeaconScheduler,
    BeaconsOn,
    BeaconState,
    StationsHeard,
    StationStarted,
)
from pyrsos.transport.runtime import RuntimeConfig
from tests.scenarios import SIM, StationConfig
from tests.sim_harness import Host
from tests.sim_runtime import runtime_station

TLVS = (LinkProfiles((ProfileRef(0x8001, 1),)),)


def beacon_airtime_ms(callsign: str) -> int:
    """T_b measured on Pyrsos-SIM: one beacon burst in the robust mode."""
    body = Beacon(0, Capability.DATAGRAM, 100, 7, TLVS)
    frame = encode_frame(Frame(DiscoveryHeader(FrameType.BEACON, 0, callsign, None), body))
    return profile.airtime_ms(3 + 2 + len(frame), 0)  # burst header, length, frame (A.3)


def test_beacon_intervals_follow_the_formula_and_keep_occupancy() -> None:
    stations = [f"SV{n}{x}AA" for x in "AB" for n in range(6)]
    t_b = beacon_airtime_ms(stations[0])
    sim = Simulation(42)
    hosts = []
    for i, call in enumerate(stations):
        adapter = sim.add_station(call)
        cfg = BeaconConfig(call, Capability.DATAGRAM, 7, TLVS, airtime_ms=t_b, occupancy=0.05)
        host = Host(sim, adapter, BeaconScheduler(cfg), BeaconState(), 1000 * i)
        host.feed(StationsHeard(len(stations) - 1))
        host.feed(BeaconsOn())
        host.feed(StationStarted())
        hosts.append(host)
    hours = 6
    sim.run(until_ms=hours * 3_600_000)

    t_i = len(stations) * t_b * 20  # N x T_b / C with C = 5 %
    gaps = [b[0] - a[0] for h in hosts for a, b in zip(h.sent, h.sent[1:], strict=False)]
    # Spec 6.2: randomized by +/- 25 % around T_i.
    assert min(gaps) >= t_i * 3 // 4 and max(gaps) <= t_i * 5 // 4
    assert statistics.mean(gaps) == pytest.approx(t_i, rel=0.02)
    # Nobody beacons in the start-up silence.
    assert min(h.sent[0][0] for h in hosts) >= 120_000
    # Channel occupancy by beacons stays at or below the 5 % target.
    on_air = sum(len(h.sent) for h in hosts) * t_b
    assert on_air / (hours * 3_600_000 - 120_000) <= 0.05 * 1.02
    # Every beacon advertises TTL >= 2.5 x T_i.
    ttls = {frame.body.presence_ttl for h in hosts for _, frame in h.sent}  # type: ignore[union-attr]
    assert ttls == {-(-t_i * 5 // 2000)}


def test_stations_that_start_together_find_each_other_without_crowding_the_channel() -> None:
    # Decision 0129: five stations, each knowing nobody after the start-up silence.
    calls = [f"SV{n}AA" for n in range(5)]
    sim = Simulation(7)
    stations = []
    for call in calls:
        beacon = BeaconConfig(call, Capability.DATAGRAM, 7, TLVS)
        config = StationConfig(call, (SIM,), Capability.DATAGRAM, 4096, 64)
        stations.append(
            runtime_station(sim, RuntimeConfig(config, (), beacon=beacon, beacons_on=True))
        )
        stations[-1].runtime.start()
    sim.run(until_ms=240_000)  # two minutes after the silence
    for me, station in zip(calls, stations, strict=True):
        assert station.runtime.presence.recent(sim.now_ms) == [c for c in calls if c != me]
    sim.run(until_ms=720_000)
    beacons = [r for r in sim.capture.records if r["dir"] == "tx"]
    # Ten minutes at the target of 5 %, with T_b = 2.0 s (spec 6.2, 16.1).
    assert len(beacons) * 2_000 <= 600_000 * 0.05
