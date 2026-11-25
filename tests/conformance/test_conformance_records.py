# SPDX-License-Identifier: AGPL-3.0-or-later
"""Record conformance R01 and R04 through the station runtime (spec 7.2 to 7.6; T4.1).

The receiving station's record machines arrive with T4.2 to T4.4; here the
peer's RECORD_ACK frames are written by the test, in the peer's session
direction and sequence space, and sent into the sender's runtime.
"""

import pytest

from pyrsos.codec import (
    DecodeContext,
    Frame,
    SessionHeader,
    decode_body,
    decode_envelope,
    encode_frame,
)
from pyrsos.codec.frames import AckAccepted, AckPartial, RecordAck, RecordFragment, RecordSingle
from pyrsos.codec.registry import FrameType
from pyrsos.state import Outcome, RecordDone
from tests.sim.test_runtime_in_simulation import A, connected, pair
from tests.sim_runtime import RuntimeStation

CTX = DecodeContext(256, 128)


def peer_ack(a: RuntimeStation, b: RuntimeStation, sid: int, *entries: object) -> None:
    """B's RECORD_ACK, stamped from B's own session sequence space, into A."""
    peer = b.runtime.session_for(sid)
    assert peer is not None
    header = SessionHeader(FrameType.RECORD_ACK, sid, peer.next_sequence, True, False)
    peer.next_sequence = (peer.next_sequence + 1) % 0x10000
    a.runtime.receive(encode_frame(Frame(header, RecordAck(64, entries))))  # type: ignore[arg-type]


def record_frames(sim: object, station: str) -> list[tuple[int, int, object]]:
    """(time, sequence, body) of every record frame the station sent."""
    out = []
    for r in sim.capture.records:  # type: ignore[attr-defined]
        if r["station"] != station or r["dir"] != "tx":
            continue
        raw = decode_envelope(bytes.fromhex(r["frame"]), CTX)
        if raw.header.type in (FrameType.RECORD_SINGLE, FrameType.RECORD_FRAGMENT):
            out.append((r["t"], raw.header.sequence, decode_body(raw.header.type, raw.payload)))
    return out


def run_until(sim: object, done: object, limit_ms: int = 60_000) -> None:
    end = sim.now_ms + limit_ms  # type: ignore[attr-defined]
    while not done() and sim.now_ms < end:  # type: ignore[attr-defined,operator]
        sim.run(until_ms=sim.now_ms + 100)  # type: ignore[attr-defined]


def results(a: RuntimeStation) -> list[RecordDone]:
    return [r for _, _, r in a.runtime.record_results if isinstance(r, RecordDone)]


@pytest.mark.conformance("R01")
def test_R01_single_frame_record_is_accepted() -> None:
    sim, a, b = pair(seed=21)
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    sid = a.runtime.sessions[key].session_id or 0
    record_id = a.runtime.send_record(key, 1, "Γεια από SV1TEU".encode())
    assert record_id == 0
    run_until(sim, lambda: record_frames(sim, A))
    ((_, _, body),) = record_frames(sim, A)
    assert body == RecordSingle(1, 0, "Γεια από SV1TEU".encode())  # RECORD_SINGLE
    peer_ack(a, b, sid, AckAccepted(1, 0))
    assert results(a) == [RecordDone(1, 0, Outcome.ACCEPTED)]


@pytest.mark.conformance("R04")
def test_R04_only_missing_fragments_are_resent() -> None:
    sim, a, b = pair(seed=22)
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    sid = a.runtime.sessions[key].session_id or 0
    data = bytes(range(256)) * 3  # four fragments at a 256-byte MTU
    assert a.runtime.send_record(key, 1, data) == 0
    run_until(sim, lambda: len(record_frames(sim, A)) == 4)
    first = record_frames(sim, A)
    assert sorted(b.index for _, _, b in first) == [0, 1, 2, 3]  # type: ignore[attr-defined]
    peer_ack(a, b, sid, AckPartial(1, 0, 0, bytes([0b1011])))  # holds 0, 1, 3
    sim.run(until_ms=sim.now_ms + 120_000)  # ACK timeouts pass; B never answers
    again = record_frames(sim, A)[len(first) :]
    assert again and {b.index for _, _, b in again} == {2}  # type: ignore[attr-defined]
    assert len({seq for _, seq, _ in again}) == len(again)  # each a new frame
    original = next(b for _, _, b in first if b.index == 2)  # type: ignore[attr-defined]
    assert isinstance(again[0][2], RecordFragment) and again[0][2] == original  # identical bytes
    assert again[0][1] not in {seq for _, seq, _ in first}  # a new sequence number
    peer_ack(a, b, sid, AckAccepted(1, 0))
    assert results(a) == [RecordDone(1, 0, Outcome.ACCEPTED)]
    assert b"".join(b.fragment for _, _, b in sorted(first, key=lambda x: x[2].index)) == data  # type: ignore[attr-defined]
