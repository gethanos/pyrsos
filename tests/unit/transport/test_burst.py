# SPDX-License-Identifier: AGPL-3.0-or-later
"""Several frames in one burst (spec 11.1; decision 0115)."""

from collections import defaultdict

from pyrsos.codec import CallsignId, DecodeContext, Frame, LinkProbe, SessionHeader, decode_envelope
from pyrsos.codec.registry import FrameType
from pyrsos.sim import Simulation
from pyrsos.transport.runtime import (
    POLL_FLOOR_MS,
    SHARED_BURST_FRAMES,
    Answer,
    Priority,
    StationRuntime,
)
from pyrsos.transport.scheduler import Lane, Queued, TxQueue
from tests.sim.test_runtime_in_simulation import IM, A, B, connected, pair
from tests.sim_runtime import RuntimeStation

CTX = DecodeContext(256, 128)
Burst = list[SessionHeader]


def bursts(sim: Simulation, station: str) -> list[Burst]:
    """The headers of each burst the station sent, from the capture."""
    sent: dict[int, Burst] = defaultdict(list)
    for r in sim.capture.records:
        if r["station"] == station and r["dir"] == "tx":
            header = decode_envelope(bytes.fromhex(r["frame"]), CTX).header
            sent[r["t"]].append(header)  # type: ignore[arg-type]
    return list(sent.values())


def session(**kw: object) -> tuple[Simulation, RuntimeStation, RuntimeStation, int, int]:
    sim, a, b = pair(**kw)  # type: ignore[arg-type]
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    b.runtime.register_application(IM.app, lambda record: Answer(True))
    return sim, a, b, key, a.runtime.sessions[key].session_id or 0


def queue(
    rt: StationRuntime, key: int, sid: int, kind: FrameType, body: object, **kw: bool
) -> Frame:
    """A control frame of the session, waiting for the channel."""
    poll = kw.get("poll", False)
    frame = Frame(SessionHeader(kind, sid, 900 + len(rt._tx), False, poll), body)  # type: ignore[arg-type]
    from pyrsos.codec import encode_frame

    rt._tx.push(Queued(frame, encode_frame(frame), key))
    return frame


def test_a_long_records_fragments_share_bursts_and_it_arrives_whole() -> None:
    sim, a, b, key, _ = session()
    a.adapter.data_mode = 2  # fast enough that several fragments fit the 10 s of A.1
    record = bytes(range(256)) * 6
    a.runtime.send_record(key, 1, record)
    sim.run(until_ms=sim.now_ms + 60_000)
    assert [r.data for _, _, r in b.runtime.received_records] == [record]
    carrying = [x for x in bursts(sim, A) if x[0].type == FrameType.RECORD_FRAGMENT]
    assert [len(x) for x in carrying] == [7]  # one burst
    assert a.port.violations == b.port.violations == []


def test_only_the_last_frame_of_a_burst_polls_and_session_frames_go_alone() -> None:
    sim, a, b, key, _ = session()
    a.adapter.data_mode = b.adapter.data_mode = 2
    peer = b.runtime.session_for(a.runtime.sessions[key].session_id or 0)
    assert peer is not None
    for n in range(12):
        a.runtime.send_record(key, 1, bytes([n]) * (50 + 90 * n))
        b.runtime.send_record(peer.key, 1, bytes([n]) * 300)
    sim.run(until_ms=sim.now_ms + 300_000)
    a.runtime.disconnect(key)
    sim.run(until_ms=sim.now_ms + 60_000)
    sent = bursts(sim, A) + bursts(sim, B)
    assert any(len(x) > 1 for x in sent)
    for burst in sent:
        assert not any(getattr(h, "poll", False) for h in burst[:-1])
        if len(burst) > 1:
            assert {h.type for h in burst} <= SHARED_BURST_FRAMES


def test_an_acknowledgement_takes_a_short_record_along() -> None:
    sim, a, _, key, sid = session()
    rt = a.runtime
    queue(rt, key, sid, FrameType.CALLSIGN_ID, CallsignId(A))
    rt.send_record(key, 1, b"short")
    sim.run(until_ms=sim.now_ms + 20_000)
    kinds = [[h.type for h in burst] for burst in bursts(sim, A)]
    assert [FrameType.CALLSIGN_ID, FrameType.RECORD_SINGLE] in kinds


def test_nothing_starts_before_the_whole_burst_is_dealt_with() -> None:
    # The last frame of the burst gives the peer the floor. Dealing with the ones
    # before it must not start the next burst.
    sim, a, b, key, sid = session()
    rt = a.runtime
    b.adapter.closed = True  # nobody answers
    rt._tx.clear()
    waiting = queue(rt, key, sid, FrameType.CALLSIGN_ID, CallsignId(A))
    first = Frame(SessionHeader(FrameType.CALLSIGN_ID, sid, 50, False, False), CallsignId(A))
    last = Frame(SessionHeader(FrameType.LINK_PROBE, sid, 51, False, True), LinkProbe(9, 0, 0))
    rt._in_flight, rt._transmitting = (first, last), True
    before = len(bursts(sim, A))
    rt.transmitted(True)
    assert rt._floor_until == rt.now() + POLL_FLOOR_MS
    assert not rt._transmitting and waiting in [e.frame for e in rt._tx]
    sim.run(until_ms=sim.now_ms + POLL_FLOOR_MS - 1)
    assert len(bursts(sim, A)) == before


def test_a_refused_burst_leaves_the_queue_as_it_was() -> None:
    _, a, _, key, sid = session()
    rt = a.runtime
    rt._tx.clear()
    for _ in range(3):
        queue(rt, key, sid, FrameType.CALLSIGN_ID, CallsignId(A))
    before = list(rt._tx)
    asked: list[int] = []

    def refuse(frames: tuple[bytes, ...], robust: bool) -> tuple[str, int | None]:
        asked.append(len(frames))
        return "busy", None

    a.port.transmit = refuse  # type: ignore[method-assign]
    rt._transmit()
    assert asked == [3] and list(rt._tx) == before and rt._in_flight == ()


def test_a_burst_that_failed_gives_every_frame_back() -> None:
    sim, a, b, key, _ = session()
    a.adapter.data_mode = 2
    a.runtime.send_record(key, 1, bytes(1_000))
    sim.run(until_ms=sim.now_ms + 1_000)
    while not a.runtime._in_flight:
        sim.run(until_ms=sim.now_ms + 50)
    lost = a.runtime._in_flight
    assert len(lost) > 1
    a.runtime.transmitted(False)
    waiting = [e.frame.body for e in a.runtime._tx] + [f.body for f in a.runtime._in_flight]
    assert all(frame.body in waiting for frame in lost)


def test_frames_heard_together_count_once_as_other_stations_traffic() -> None:
    _, a, _, _, _ = session()
    rt = a.runtime
    rt._external.clear()
    header = SessionHeader(FrameType.RECORD_ACK, 0x7777, 1, False, False)  # nobody we know
    for size in (20, 60, 40):
        rt._note_external(header, bytes(size), rt.now())
    assert list(rt._external) == [(rt.now(), a.port.on_air_ms(bytes(60), True))]


def test_the_queue_can_be_put_back() -> None:
    probe = Frame(SessionHeader(FrameType.LINK_PROBE, 1, 0, False, False), LinkProbe(1, 0, 0))
    q = TxQueue(quantum=100)
    for n, flow in enumerate([(1, 1), (1, 2), (1, 1)]):
        q.push(Queued(probe, bytes([n]) * 80, 1, Lane.NORMAL, flow))

    def order() -> list[bytes]:
        found = []
        while (index := q.choose(lambda e: True)) is not None:
            found.append(q.take(index).data[:1])
        return found

    restore = q.saved()
    first = order()
    assert len(first) == 3 and not len(q)
    restore()
    assert order() == first  # the same frames, and the same fairness between flows


def test_a_priority_class_is_not_overtaken_inside_a_burst() -> None:
    sim, a, _, key, _ = session(priorities={IM.app: Priority.BULK})
    a.adapter.data_mode = 2
    a.runtime.send_record(key, 1, bytes(900))
    sim.run(until_ms=sim.now_ms + 60_000)
    # Control goes before data in every burst that has both.
    data = {FrameType.RECORD_SINGLE, FrameType.RECORD_FRAGMENT}
    for burst in bursts(sim, A):
        seen = [h.type in data for h in burst]
        assert seen == sorted(seen)
