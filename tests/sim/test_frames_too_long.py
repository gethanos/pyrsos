# SPDX-License-Identifier: AGPL-3.0-or-later
"""Discovery frames longer than the link profile carries (decision 0125)."""

import dataclasses

from pyrsos.codec.registry import Capability, FrameType, SessionRejectReason
from pyrsos.codec.tlv import LinkProfiles
from pyrsos.sim import Simulation
from pyrsos.state import BeaconConfig, Phase
from tests.sim.test_runtime_in_simulation import IM, SIM, A, B, cfg, kinds, pair, sent_types
from tests.sim_runtime import RuntimeStation, runtime_station


def shorten(station: RuntimeStation, longest: int) -> None:
    """As on a link profile whose discovery maximum is ``longest`` bytes."""
    rt = station.runtime
    rt.cfg = dataclasses.replace(
        rt.cfg, context=dataclasses.replace(rt.cfg.context, discovery_max=longest)
    )


def test_a_request_that_is_too_long_fails_at_once_and_keys_nothing() -> None:
    sim, a, _ = pair()
    sim.run(until_ms=130_000)
    shorten(a, 40)
    key = a.runtime.connect(B, (IM.app,))
    assert a.runtime.sessions[key].state.phase is Phase.CLOSED
    assert kinds(a) == ["frame_too_long"]
    assert any("SESSION_REQUEST of" in what and "at most 40" in what for _, what in a.runtime.log)
    sim.run(until_ms=sim.now_ms + 200_000)
    assert a.controller.radio.keyed_count == 0  # type: ignore[attr-defined]
    shorten(a, 128)  # the next call is not held up by it
    key = a.runtime.connect(B, (IM.app,))
    sim.run(until_ms=sim.now_ms + 60_000)
    assert a.runtime.sessions[key].state.phase is Phase.CONNECTED


def test_an_accept_that_is_too_long_becomes_a_reject() -> None:
    sim, a, b = pair(b_auto=False)
    sim.run(until_ms=130_000)
    key = a.runtime.connect(B, (IM.app,))
    while kinds(b) != ["request"]:
        sim.run(until_ms=sim.now_ms + 1_000)
        assert sim.now_ms < 200_000
    shorten(b, 40)  # the request's 44 bytes were not too many, the accept's 43 are
    b.runtime.decide(next(iter(b.runtime.sessions)), accept=True)
    sim.run(until_ms=sim.now_ms + 60_000)
    ((_, _, note),) = a.runtime.notes
    assert note.kind == "rejected" and note.reason == SessionRejectReason.RESOURCE_LIMIT
    assert a.runtime.sessions[key].state.phase is Phase.CLOSED
    assert set(sent_types(sim, B)) == {FrameType.SESSION_REJECT}
    assert all(s.state.phase is Phase.CLOSED for s in b.runtime.sessions.values())


def test_a_beacon_that_is_too_long_keys_nothing() -> None:
    beacon = BeaconConfig(A, Capability.DATAGRAM, 7, (LinkProfiles((SIM,)),))
    sim = Simulation(1)
    a = runtime_station(sim, cfg(A, beacon=beacon, beacons_on=True))
    shorten(a, 28)
    a.runtime.start()
    sim.run(until_ms=600_000)
    said = [what for _, what in a.runtime.log if what.startswith("BEACON of")]
    assert len(said) > 1  # it goes on asking, and says so each time
    assert sent_types(sim, A) == [] and a.controller.radio.keyed_count == 0  # type: ignore[attr-defined]
