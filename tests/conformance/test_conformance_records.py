# SPDX-License-Identifier: AGPL-3.0-or-later
"""Record conformance R01 and R04 through the station runtime (spec 7.2 to 7.6; T4.1).

In R01 and R04 the peer's RECORD_ACK frames are written by the test, in the
peer's session direction and sequence space, and sent into the sender's
runtime, so the sender's reaction to an exact acknowledgement can be checked.
"""

import random
from collections.abc import Callable

import pytest

from pyrsos.codec import (
    DecodeContext,
    Frame,
    ProfileRef,
    SessionHeader,
    decode_body,
    decode_envelope,
    encode_frame,
)
from pyrsos.codec.frames import AckAccepted, AckPartial, RecordAck, RecordFragment, RecordSingle
from pyrsos.codec.registry import FrameType
from pyrsos.sim import Simulation
from pyrsos.state import (
    ChannelUp,
    Final,
    FrameReceived,
    FrameSent,
    Outcome,
    ReceiverConfig,
    ReceiverState,
    RecordComplete,
    RecordDone,
    RecordReceiver,
    RecordSender,
    SenderConfig,
    SendFrame,
    SendRecord,
    Status,
)
from pyrsos.state.records import FRAGMENT_OVERHEAD
from pyrsos.transport.runtime import Answer, ReceivedRecord
from tests.sim.test_runtime_in_simulation import A, connected, pair
from tests.sim_runtime import RuntimeStation, waits

CTX = DecodeContext(256, 128)
IM_APP = ProfileRef(0x0001, 1)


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


def run_until(sim: Simulation, done: Callable[[], object], limit_ms: int = 60_000) -> None:
    """Runs until ``done()``. Not to get there in the time that the modem's bursts allow is
    a failure."""
    end = sim.now_ms + waits(limit_ms)
    while not done():
        assert sim.now_ms < end, f"not done after {waits(limit_ms) // 1_000} s"
        sim.run(until_ms=sim.now_ms + 100)


def three_fragments(a: RuntimeStation) -> bytes:
    """A record of two full fragments and a short one, whatever the adapter's MTU."""
    return bytes(2 * (a.adapter.capabilities.mtu - FRAGMENT_OVERHEAD) + 40)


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


def fragment_room(station: RuntimeStation) -> int:
    """The bytes of a record that a full fragment carries on the station's link."""
    declared = station.adapter.capabilities
    return (declared.fragment_max or declared.mtu) - FRAGMENT_OVERHEAD


@pytest.mark.conformance("R04")
def test_R04_only_missing_fragments_are_resent() -> None:
    sim, a, b = pair(seed=22)
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    sid = a.runtime.sessions[key].session_id or 0
    # Four fragments whatever the adapter's sizes: three full ones and a short one.
    room = fragment_room(a)
    data = (bytes(range(256)) * 4)[: 3 * room + 40]
    # Only the ACKs this test writes reach A, so the partial state is exact.
    a.port.drop_rx = lambda frame: decode_envelope(frame, CTX).header.type is FrameType.RECORD_ACK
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


# ------------------------------------------------------------- the receiver (T4.2)


def _receiver(max_record: int = 100_000) -> tuple[RecordReceiver, ReceiverState]:
    rx = RecordReceiver(ReceiverConfig(0x3A7C51E2, True, max_record))
    return rx, rx.step(ReceiverState(), ChannelUp(1), 0).state


def _fragment(rid: int, index: int, count: int, data: bytes) -> FrameReceived:
    header = SessionHeader(FrameType.RECORD_FRAGMENT, 0x3A7C51E2, 1, False, False)
    return FrameReceived(Frame(header, RecordFragment(1, rid, index, count, data)))


def test_a_lost_ack_makes_no_held_fragment_go_again() -> None:
    # Decision 0118: B holds 0 to 9 and 11. The ACKs it sent on the way are lost, the
    # next one arrives, and A sends the only fragment missing.
    sim, a, b = pair(seed=22)
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    b.runtime.register_application(IM_APP, lambda record: Answer(True))
    room = fragment_room(a)
    lost = {"fragment 10": 1}

    def on_fragment(frame: bytes) -> bool:
        raw = decode_envelope(frame, CTX)
        if raw.header.type is not FrameType.RECORD_FRAGMENT or not lost["fragment 10"]:
            return False
        body = decode_body(raw.header.type, raw.payload)
        assert isinstance(body, RecordFragment)
        lost["fragment 10"] -= body.index == 10
        return body.index == 10

    held: list[int] = []

    def on_ack(frame: bytes) -> bool:
        raw = decode_envelope(frame, CTX)
        if raw.header.type is not FrameType.RECORD_ACK:
            return False
        session = b.runtime.session_for(raw.header.session_id)  # type: ignore[union-attr]
        assert session is not None and session.receiver is not None
        partial = session.receiver.records(1).partial.get(0)
        held.append(12 if partial is None else len(partial.parts))
        return held[-1] < 11  # until B holds all but fragment 10

    b.port.drop_rx, a.port.drop_rx = on_fragment, on_ack
    a.runtime.send_record(key, 1, bytes(range(256)) * (12 * room // 256) + bytes(12 * room % 256))
    run_until(sim, lambda: bool(held) and held[-1] == 11, limit_ms=900_000)
    assert held[-1] == 11
    run_for(sim, 200)
    before = len(record_frames(sim, A))
    run_until(sim, lambda: bool(results(a)), limit_ms=900_000)
    assert results(a) == [RecordDone(1, 0, Outcome.ACCEPTED)]
    again = [body.index for _, _, body in record_frames(sim, A)[before:]]  # type: ignore[attr-defined]
    assert again == [10]


@pytest.mark.conformance("R02")
def test_R02_300_fragment_record_out_of_order() -> None:
    rx, state = _receiver()
    data = bytes(random.Random(3).randrange(256) for _ in range(300 * 200))
    pieces = [data[i * 200 : (i + 1) * 200] for i in range(300)]
    order = list(range(300))
    random.Random(4).shuffle(order)
    delivered = []
    for i in order:
        step = rx.step(state, _fragment(0, i, 300, pieces[i]), 0)
        state = step.state
        delivered += [a for a in step.actions if isinstance(a, RecordComplete)]
    assert delivered == [RecordComplete(1, 0, data)]  # correct reassembly, once


@pytest.mark.conformance("R05")
def test_R05_conflicting_fragment_bytes_or_count() -> None:
    for second in (_fragment(0, 0, 3, b"other"), _fragment(0, 1, 4, b"b")):
        rx, state = _receiver()
        state = rx.step(state, _fragment(0, 0, 3, b"a"), 0).state
        state = rx.step(state, second, 0).state
        assert state.status(1, 0) == Final(Status.REJECTED, 0x02)


@pytest.mark.conformance("R06")
def test_R06_count_or_running_total_above_the_maximum_record_size() -> None:
    rx, state = _receiver(max_record=1_000)
    early = rx.step(state, _fragment(0, 0, 1_001, b"a"), 0)
    assert early.state.status(1, 0) == Final(Status.REJECTED, 0x01)  # before any allocation
    assert early.state.held_bytes == 0
    state = rx.step(state, _fragment(1, 0, 3, b"a" * 600), 0).state
    over = rx.step(state, _fragment(1, 1, 3, b"b" * 401), 0)
    assert over.state.status(1, 1) == Final(Status.REJECTED, 0x01)  # at the overflow
    assert over.state.held_bytes == 0


@pytest.mark.conformance("R11")
def test_R11_bitmap_bits_beyond_the_count_are_ignored() -> None:

    tx = RecordSender(SenderConfig(0x3A7C51E2, False, 256, 4096, 64))
    step = tx.step(tx.initial(), SendRecord(1, b"z" * 400), 0)  # two fragments
    state = step.state
    for a in step.actions:
        if isinstance(a, SendFrame):
            state = tx.step(state, FrameSent(a.frame), 0).state
    header = SessionHeader(FrameType.RECORD_ACK, 0x3A7C51E2, 9, True, False)
    bad = RecordAck(64, (AckPartial(1, 0, 0, bytes([0b0000_0101])),))  # bit 2: no fragment 2
    after = tx.step(state, FrameReceived(Frame(header, bad)), 1).state
    assert after.records[(1, 0)].held == frozenset()  # the whole entry is ignored


# ---------------------------------------------------- acknowledgement (T4.3)


@pytest.mark.conformance("R03")
def test_R03_partial_acks_across_several_frames_accumulate() -> None:
    sid = 0x3A7C51E2
    tx = RecordSender(SenderConfig(sid, False, 256, 100_000, 400))
    rx = RecordReceiver(ReceiverConfig(sid, True, 100_000))
    rstate = rx.step(ReceiverState(), ChannelUp(1), 0).state
    step = tx.step(tx.initial(), SendRecord(1, bytes(300 * 236)), 0)
    pending = [a.frame for a in step.actions if isinstance(a, SendFrame)]
    tstate, sent = step.state, []
    while pending:  # each frame goes on the air; the sender hands out the next ones
        frame = pending.pop(0)
        sent.append(frame)
        after = tx.step(tstate, FrameSent(frame), 0)
        tstate = after.state
        pending += [a.frame for a in after.actions if isinstance(a, SendFrame)]
    assert len(sent) == 300
    lost = {5, 150, 270}
    for frame in sent:
        if frame.body.index not in lost:  # type: ignore[union-attr]
            rstate = rx.step(rstate, FrameReceived(frame), 0).state
    first = rx.entry(rstate, 1, 0)  # base 0: fragments 0 to 255
    rstate = rx.step(rstate, FrameReceived(sent[5]), 0).state
    second = rx.entry(rstate, 1, 0)  # base 48: fragments 48 to 299
    assert isinstance(first, AckPartial) and isinstance(second, AckPartial)
    assert (first.base, second.base) == (0, 48)

    def deliver(state: object, entry: object) -> object:
        header = SessionHeader(FrameType.RECORD_ACK, sid, 9, True, False)
        return tx.step(state, FrameReceived(Frame(header, RecordAck(400, (entry,)))), 1).state  # type: ignore[arg-type]

    tstate = deliver(tstate, first)
    tstate = deliver(tstate, second)
    held = tstate.records[(1, 0)].held  # type: ignore[attr-defined]
    # The union of both: 5 arrived later but neither ACK reports it.
    assert held == frozenset(range(300)) - {5, 150, 270}
    tstate = deliver(tstate, first)  # an older ACK arrives late
    assert tstate.records[(1, 0)].held == held  # type: ignore[attr-defined]  # never cleared


@pytest.mark.conformance("R09")
def test_R09_lost_final_ack_gets_the_same_status_without_redelivery() -> None:
    sim, a, b = pair(seed=23)
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    peer = b.runtime.session_for(a.runtime.sessions[key].session_id or 0)
    assert peer is not None
    lost = {"n": 0}

    def drop_first_accepted(frame: bytes) -> bool:
        raw = decode_envelope(frame, CTX)
        if raw.header.type is not FrameType.RECORD_ACK or lost["n"]:
            return False
        body = decode_body(raw.header.type, raw.payload)
        if any(isinstance(e, AckAccepted) for e in body.entries):  # type: ignore[union-attr]
            lost["n"] = 1
            return True
        return False

    a.port.drop_rx = drop_first_accepted
    assert a.runtime.send_record(key, 1, b"once only") == 0
    answered = False
    for _ in range(600):
        sim.run(until_ms=sim.now_ms + 1_000)
        if b.runtime.received_records and not answered:
            _, _, got = b.runtime.received_records[0]
            b.runtime.answer_record(peer.key, got.channel, got.record_id, accepted=True)
            answered = True
        if results(a):
            break
    assert lost["n"] == 1  # the final ACK was lost once
    assert results(a) == [RecordDone(1, 0, Outcome.ACCEPTED)]  # the same final status
    assert len(b.runtime.received_records) == 1  # delivered once, never again


# --------------------------------------------- the application path (T4.4)


def run_for(sim: object, ms: int) -> None:
    sim.run(until_ms=sim.now_ms + ms)  # type: ignore[attr-defined]


@pytest.mark.conformance("R07")
def test_R07_received_then_a_slow_application() -> None:
    sim, a, b = pair(seed=24)
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    waiting: list[ReceivedRecord] = []
    b.runtime.register_application(IM_APP, lambda record: waiting.append(record))  # answers later
    a.runtime.send_record(key, 1, three_fragments(a))
    run_until(sim, lambda: bool(waiting))
    run_for(sim, waits(5_000))
    sender = a.runtime.sessions[key].records
    assert sender is not None and sender.records[(1, 0)].received  # RECEIVED reached A
    sent_before = len(record_frames(sim, A))
    run_for(sim, 15_000)  # the application takes its time
    assert len(record_frames(sim, A)) == sent_before  # no retransmission meanwhile
    record = waiting[0]
    b.runtime.answer_record(record.session, record.channel, record.record_id, accepted=True)
    run_until(sim, lambda: bool(results(a)))
    assert results(a) == [RecordDone(1, 0, Outcome.ACCEPTED)]  # ACCEPTED later


@pytest.mark.conformance("R08")
def test_R08_application_timeout() -> None:
    sim, a, b = pair(seed=25)
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    a.runtime.send_record(key, 1, b"nobody answers")  # B has no application for it
    run_until(sim, lambda: bool(results(a)), limit_ms=120_000)
    assert results(a) == [RecordDone(1, 0, Outcome.REJECTED, 0x84)]
    peer = b.runtime.session_for(a.runtime.sessions[key].session_id or 0)
    assert peer is not None and peer.receiver is not None
    assert peer.receiver.status(1, 0) == Final(Status.REJECTED, 0x84)
    assert peer.receiver.held_bytes == 0


# ------------------------------------------------- cancel and expiry (T4.6)


@pytest.mark.conformance("R10")
def test_R10_cancel_before_and_after_acceptance() -> None:
    # Before: the application holds the record unanswered; the cancel wins.
    sim, a, b = pair(seed=26)
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    held: list[ReceivedRecord] = []
    b.runtime.register_application(IM_APP, lambda record: held.append(record))
    a.runtime.send_record(key, 1, three_fragments(a))
    run_until(sim, lambda: bool(held))
    a.runtime.cancel_record(key, 1, 0)
    run_until(sim, lambda: bool(results(a)))
    assert results(a) == [RecordDone(1, 0, Outcome.REJECTED, 0x05)]
    assert [r.record_id for _, _, r in b.runtime.withdrawn_records] == [0]
    # After: the application accepted, but its answer has not reached the
    # sender yet; the cancel is answered ACCEPTED.
    sim, a, b = pair(seed=27)
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    b.runtime.register_application(IM_APP, lambda record: Answer(True))
    deaf = {"on": True}
    a.port.drop_rx = lambda frame: (
        deaf["on"] and decode_envelope(frame, CTX).header.type is FrameType.RECORD_ACK
    )
    a.runtime.send_record(key, 1, b"already taken")
    run_until(sim, lambda: bool(b.runtime.received_records))
    run_for(sim, waits(5_000))
    a.runtime.cancel_record(key, 1, 0)
    deaf["on"] = False
    run_until(sim, lambda: bool(results(a)))
    assert results(a) == [RecordDone(1, 0, Outcome.ACCEPTED)]


@pytest.mark.conformance("R12")
def test_R12_retry_exhaustion_is_reported_as_delivery_unknown() -> None:
    sim, a, b = pair(seed=28)
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    b.port.drop_rx = lambda frame: True  # B hears nothing more
    a.runtime.send_record(key, 1, b"into the void")
    run_until(sim, lambda: bool(results(a)), limit_ms=900_000)
    assert results(a) == [RecordDone(1, 0, Outcome.DELIVERY_UNKNOWN)]
    tries = [body for _, _, body in record_frames(sim, A)]
    assert len(tries) == 1 + 6  # the first send and six retries, never more
