# SPDX-License-Identifier: AGPL-3.0-or-later
"""Packed records between two stations, and with one that does not take them, as every release
up to 0.5.0 (spec 5.6 bit 3, 7.2; decision 0178)."""

import pytest

from pyrsos.codec import decode_envelope, encode_frame
from pyrsos.codec.envelopes import RECORD_DATA
from pyrsos.codec.frames import RecordSingle
from pyrsos.codec.interface import Frame, SessionHeader
from pyrsos.codec.registry import Capability, FrameType
from pyrsos.sim import Simulation
from pyrsos.state import Phase, StationConfig
from pyrsos.transport.runtime import RuntimeConfig
from tests.sim.test_runtime_in_simulation import CTX, IM, SIM, A, B
from tests.sim_runtime import RuntimeStation, runtime_station

PLAIN = Capability.DATAGRAM
PACKS = PLAIN | Capability.PACKED_RECORDS
REPORT = "Κατάσταση: ομαλή. Ρεύμα: όχι. Νερό: ναι. Δρόμοι: ανοιχτοί. Ανάγκες: καμία. ".encode() * 4


def two(ours: Capability, theirs: Capability) -> tuple[Simulation, list[RuntimeStation], int]:
    sim, stations = Simulation(1), []
    for call, capabilities in ((A, ours), (B, theirs)):
        config = StationConfig(call, (SIM,), capabilities, 20_000, 64)
        cfg = RuntimeConfig(config, (IM,), auto_accept=True)
        stations.append(runtime_station(sim, cfg, duty_fraction=1.0))
        stations[-1].runtime.start()
    sim.run(until_ms=130_000)
    key = stations[0].runtime.connect(B, (IM.app,))
    sim.run(until_ms=sim.now_ms + 60_000)
    assert stations[0].runtime.sessions[key].state.phase is Phase.CONNECTED
    return sim, stations, key


def record_frames(sim: Simulation) -> list[SessionHeader]:
    sent = [r["frame"] for r in sim.capture.records if r["dir"] == "tx"]
    found = [decode_envelope(bytes.fromhex(f), CTX).header for f in sent]
    return [h for h in found if isinstance(h, SessionHeader) and h.type in RECORD_DATA]


@pytest.mark.parametrize(
    ("ours", "theirs", "goes_packed"),
    [(PACKS, PACKS, True), (PACKS, PLAIN, False), (PLAIN, PACKS, False), (PLAIN, PLAIN, False)],
)
def test_a_record_arrives_whatever_the_two_stations_take(
    ours: Capability, theirs: Capability, goes_packed: bool
) -> None:
    sim, (a, b), key = two(ours, theirs)
    a.runtime.send_record(key, 1, REPORT)
    a.runtime.send_record(key, 1, b"73")
    sim.run(until_ms=sim.now_ms + 120_000)
    assert [r.data for _, _, r in b.runtime.received_records] == [REPORT, b"73"]
    headers = record_frames(sim)
    assert any(h.packed for h in headers) is goes_packed
    assert not all(h.packed for h in headers)  # the short one is as it is


def test_a_packed_record_that_was_not_agreed_on_is_ignored() -> None:
    sim, (_, b), _ = two(PACKS, PLAIN)
    (session,) = b.runtime.sessions.values()
    sid = session.session_id
    assert sid is not None
    header = SessionHeader(FrameType.RECORD_SINGLE, sid, 500, False, True, True)
    b.runtime.receive(encode_frame(Frame(header, RecordSingle(1, 0, b"\x03\x00"))))
    sim.run(until_ms=sim.now_ms + 30_000)
    assert b.runtime.received_records == []
