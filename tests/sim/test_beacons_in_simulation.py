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
from tests.sim_harness import Host

TLVS = (LinkProfiles((ProfileRef(0x8001, 1),)),)


def beacon_airtime_ms(callsign: str) -> int:
    """T_b measured on Pyrsos-SIM: one beacon burst in the robust mode."""
    body = Beacon(0, Capability.DATAGRAM, 100, 7, TLVS)
    frame = encode_frame(Frame(DiscoveryHeader(FrameType.BEACON, 0, callsign, None), body))
    return profile.airtime_ms(3 + 2 + len(frame), 0)  # burst header, length, frame (A.3)


def test_beacon_intervals_follow_the_formula_and_keep_occupancy() -> None:
    stations = [f"SV{n}AA" for n in range(10)]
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

    t_i = 10 * t_b * 20  # N x T_b / C with C = 5 %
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
