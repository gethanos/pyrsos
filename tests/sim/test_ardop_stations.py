# SPDX-License-Identifier: AGPL-3.0-or-later
"""Whole stations on ARDOP (decision 0121): the station of the other tests with another
modem in it, and no other way to it."""

import pytest

pytest.importorskip("numpy")

from pyrsos.gateway.txcontrol import SimRadio
from pyrsos.sim import PathModel, Simulation
from pyrsos.sim.audio import MODERATE
from pyrsos.state import Phase
from pyrsos.state.records import RecordDone
from pyrsos.transport.runtime import Answer
from tests.ardop import ARDOP, needs_ardop
from tests.sim.test_runtime_in_simulation import IM, A, B, cfg
from tests.sim_runtime import RuntimeStation, runtime_station, the_modem


def accepted(station: RuntimeStation) -> int:
    done = [r for _, _, r in station.runtime.record_results if isinstance(r, RecordDone)]
    assert all(r.outcome.value == "accepted" for r in done)
    return len(done)


@needs_ardop
@pytest.mark.timeout(600)
def test_records_go_both_ways_between_stations_on_ardop() -> None:
    sim = Simulation(1, PathModel(loss=0.0, snr_db=8.0))
    radios = {A: SimRadio(), B: SimRadio()}
    with the_modem(modem=ARDOP, multipath=MODERATE):
        a, b = (runtime_station(sim, cfg(name), radio=radios[name]) for name in (A, B))
    assert a.runtime.cfg.station.link_profiles == (ARDOP.profile,)
    assert a.runtime.cfg.context.mtu == 64
    for station in (a, b):
        station.runtime.start()
        station.runtime.register_application(IM.app, lambda record: Answer(True))
    sim.run(until_ms=130_000)  # after the start-up silence
    key = a.runtime.connect(B, (IM.app,))
    while a.runtime.sessions[key].state.phase is not Phase.CONNECTED:
        assert sim.now_ms < 330_000
        sim.run(until_ms=sim.now_ms + 1_000)
    there, back = [b"a" * 400, b"b" * 40], b"c" * 200
    for data in there:
        assert a.runtime.send_record(key, 1, data) is not None
    peer = b.runtime.session_for(a.runtime.sessions[key].session_id or 0)
    while peer is None or b.runtime.send_record(peer.key, 1, back) is None:
        assert sim.now_ms < 500_000
        sim.run(until_ms=sim.now_ms + 1_000)  # until b has the channel too
        peer = b.runtime.session_for(a.runtime.sessions[key].session_id or 0)
    while accepted(a) < 2 or accepted(b) < 1:
        assert sim.now_ms < 1_500_000
        sim.run(until_ms=sim.now_ms + 1_000)
    assert sorted(r.data for _, _, r in b.runtime.received_records) == sorted(there)
    assert [r.data for _, _, r in a.runtime.received_records] == [back]
    assert a.port.violations == b.port.violations == []
    assert not any(radio.keyed for radio in radios.values())
