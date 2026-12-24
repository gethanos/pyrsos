# SPDX-License-Identifier: AGPL-3.0-or-later
"""A06: a station restarting within its peer's presence TTL (spec 4.4, 6.2; T3.2)."""

import pytest

from pyrsos.codec import ProfileRef, decode_envelope
from pyrsos.codec.registry import Capability
from pyrsos.codec.tlv import LinkProfiles
from pyrsos.link_api import RxFrame
from pyrsos.sim import Simulation
from pyrsos.state import (
    BeaconConfig,
    BeaconScheduler,
    BeaconsOn,
    BeaconState,
    Presence,
    PresenceTable,
    StationsHeard,
    StationStarted,
)
from pyrsos.transport.antireplay import DiscoveryReplay, Verdict
from tests.golden import ctx_sim
from tests.sim_harness import Host

TLVS = (LinkProfiles((ProfileRef(0x8001, 1),)),)


class Listener:
    """Station B: anti-replay per source, then presence (spec 5.4 step 7, 6.2)."""

    def __init__(self) -> None:
        self.replay = DiscoveryReplay(64)
        self.presence = PresenceTable()
        self.accepted: list[tuple[int, int]] = []  # (B's clock at arrival, sequence)
        self.stale = 0

    def take(self, events: list[object]) -> None:
        for event in events:
            if not isinstance(event, RxFrame):
                continue
            raw = decode_envelope(event.data, ctx_sim())
            header = raw.header
            verdict = self.replay.check(header.source, header.sequence, event.at_ms)  # type: ignore[union-attr]
            if verdict is Verdict.ACCEPT:
                self.accepted.append((event.at_ms, header.sequence))
                self.presence.heard(header.source, event.at_ms, 160)  # type: ignore[union-attr]
            elif verdict is Verdict.STALE:
                self.stale += 1


def beaconing(sim: Simulation, adapter: object, first_sequence: int) -> Host:
    # Steady beacons from the first on: the start of decision 0129 is not tested here.
    cfg = BeaconConfig("SV1TEU", Capability.DATAGRAM, 7, TLVS, first_stations=1)
    host = Host(sim, adapter, BeaconScheduler(cfg), BeaconState(), first_sequence)  # type: ignore[arg-type]
    host.feed(StationsHeard(1))
    host.feed(BeaconsOn())
    host.feed(StationStarted())
    return host


@pytest.mark.conformance("A06")
def test_A06_restart_within_presence_ttl_is_silent_then_accepted() -> None:
    sim = Simulation(6)
    a, b = sim.add_station("SV1TEU"), sim.add_station("QD1ABC")
    listener = Listener()
    before = beaconing(sim, a, first_sequence=50_000)
    sim.run(until_ms=600_000)
    listener.take(b.drain())
    assert len(listener.accepted) >= 5 and listener.stale == 0
    last_heard = before.sent[-1][0]

    # A restarts 10 s after its last beacon, with a new random discovery
    # sequence that a receiver still holding its old state would call stale.
    restart = last_heard + 10_000
    sim.run(until_ms=restart)
    before.stop()
    after = beaconing(sim, a, first_sequence=49_000)
    assert listener.presence.presence("SV1TEU", restart) is Presence.RECENT  # within its TTL
    assert listener.replay.check("SV1TEU", 49_000, restart) is Verdict.STALE  # had it spoken now

    # Spec 4.4: silent for the discovery idle limit after start-up...
    sim.run(until_ms=restart + 119_999)
    assert after.sent == []
    # ...after which B has forgotten A's old sequence state, and A's new
    # beacons are accepted.
    sim.run(until_ms=restart + 600_000)
    listener.take(b.drain())
    new = [seq for t, seq in listener.accepted if t > restart]
    assert after.sent and min(t for t, _ in after.sent) >= restart + 120_000
    assert new[:3] == [49_000, 49_001, 49_002] and listener.stale == 0
