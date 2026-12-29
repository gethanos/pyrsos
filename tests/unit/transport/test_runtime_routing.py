# SPDX-License-Identifier: AGPL-3.0-or-later
"""Station runtime: receive routing and edge cases (spec 5.4, 6.7, 9.3; T3.6)."""

from pyrsos.codec import (
    CallsignId,
    DecodeContext,
    DiscoveryHeader,
    Frame,
    LinkProbe,
    ProfileRef,
    Resume,
    ResumeAck,
    SessionHeader,
    SessionRequest,
    decode_envelope,
    encode_envelope,
    encode_frame,
)
from pyrsos.codec.frames import ChannelRequest
from pyrsos.codec.registry import Capability, FrameType, ResumeCause, ResumeStatus
from pyrsos.recent import LINES
from pyrsos.sim import Simulation
from pyrsos.state import CallsignSent, FrameSent, Phase
from pyrsos.state.presence import RETENTION_MS
from tests.sim.test_runtime_in_simulation import IM, SIM, A, B, connected, kinds, pair
from tests.sim.test_runtime_in_simulation import cfg as cfg_station
from tests.sim_runtime import runtime_station

CTX = DecodeContext(256, 128)


def disc(
    ftype: FrameType, body: object, src: str = A, dst: str | None = B, seq: int = 500
) -> bytes:
    return encode_frame(Frame(DiscoveryHeader(ftype, seq, src, dst), body))  # type: ignore[arg-type]


def sess(ftype: FrameType, body: object, sid: int, responder: bool, seq: int) -> bytes:
    return encode_frame(Frame(SessionHeader(ftype, sid, seq, responder, False), body))  # type: ignore[arg-type]


def tx_types(sim: object, station: str, after: int) -> list[FrameType]:
    return [
        decode_envelope(bytes.fromhex(r["frame"]), CTX).header.type
        for r in sim.capture.records  # type: ignore[attr-defined]
        if r["station"] == station and r["dir"] == "tx" and r["t"] >= after
    ]


def test_frames_that_never_reach_a_machine() -> None:
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    notes = len(b.runtime.notes)
    request = SessionRequest(7, 0x1111, Capability(0), 4096, 64, (SIM,), (), ())
    b.runtime.receive(b"\x00\x01junk")  # envelope fails
    b.runtime.receive(disc(FrameType.SESSION_REQUEST, request, dst="QK1A"))  # for another station
    b.runtime.receive(disc(FrameType.SESSION_REQUEST, request, src=B))  # its own callsign
    header = DiscoveryHeader(FrameType.SESSION_REQUEST, 600, A, B)
    b.runtime.receive(encode_envelope(header, b"\x00"))  # body fails
    assert len(b.runtime.notes) == notes and b.runtime.sessions == {}


def test_duplicate_discovery_frames_are_not_processed_twice() -> None:
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    request = disc(
        FrameType.SESSION_REQUEST,
        SessionRequest(7, 0x1111, Capability(0), 4096, 64, (SIM,), (), ()),
    )
    b.runtime.receive(request)
    b.runtime.receive(request)  # the same frame again (a link repeat)
    assert len(b.runtime.sessions) == 1


def test_session_frame_checks_dir_duplicates_staleness_and_errors() -> None:
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    sid = a.runtime.sessions[key].session_id
    assert sid is not None
    resp = b.runtime.session_for(sid)
    assert resp is not None
    seq = (resp.window.highest or 0) + 1
    start = sim.now_ms
    b.runtime.receive(sess(FrameType.LINK_PROBE, LinkProbe(77, 0, 0), sid, True, seq))  # own DIR
    assert resp.window.highest == seq - 1
    probe = sess(FrameType.LINK_PROBE, LinkProbe(77, 0, 0), sid, False, seq)
    b.runtime.receive(probe)
    b.runtime.receive(probe)  # duplicate: the cached reply only (spec 9.3)
    old = sess(FrameType.LINK_PROBE, LinkProbe(78, 0, 0), sid, False, (seq - 200) % 0x10000)
    b.runtime.receive(old)  # stale
    header = SessionHeader(FrameType.RECORD_SINGLE, sid, seq + 1, False, False)
    b.runtime.receive(encode_envelope(header, b"\x00\x00\x01x"))  # channel 0: ERROR 0x0003
    sim.run(until_ms=sim.now_ms + 20_000)
    sent = tx_types(sim, B, start)
    # The cached reply to the duplicate equals the reply still waiting for the
    # channel, so one copy goes out (decision 0032).
    assert sent.count(FrameType.LINK_PROBE_REPLY) == 1 and sent.count(FrameType.ERROR) == 1
    assert any("repeat of queued LINK_PROBE_REPLY" in what for _, what in b.runtime.log)


def test_glare_through_the_runtime() -> None:
    sim, a, b = pair(b_auto=False)
    sim.run(until_ms=130_000)
    a.runtime.connect(B, (IM.app,))
    b.runtime.connect(A, (IM.app,))  # both call at once
    sim.run(until_ms=sim.now_ms + 90_000)
    up_a = [s for s in a.runtime.sessions.values() if s.state.phase is Phase.CONNECTED]
    up_b = [s for s in b.runtime.sessions.values() if s.state.phase is Phase.CONNECTED]
    assert len(up_a) == len(up_b) == 1 and up_a[0].session_id == up_b[0].session_id
    # QD1ABC is lower than SV1TEU: B keeps its own request and A answers it (6.7).
    assert up_a[0].responder and not up_b[0].responder


def test_resume_routing_and_unknown_sessions() -> None:
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    sid = a.runtime.sessions[key].session_id or 0
    start = sim.now_ms
    seq = a.runtime._discovery_sequence._next  # A's next discovery number, so B accepts it
    known = Resume(sid, ResumeCause.LINK_LOSS, 0)
    unknown = Resume(0x99999999, ResumeCause.LINK_LOSS, 0)
    b.runtime.receive(disc(FrameType.RESUME, known, seq=seq))
    b.runtime.receive(disc(FrameType.RESUME, unknown, seq=(seq + 1) % 0x10000))
    sim.run(until_ms=sim.now_ms + 10_000)
    acks = [t for t in tx_types(sim, B, start) if t is FrameType.RESUME_ACK]
    assert len(acks) == 2  # status 0 for its session, status 1 for the unknown one
    other = ResumeAck(0x12345678, ResumeStatus.RESUMED, 0)  # for no session of A
    ack = disc(FrameType.RESUME_ACK, other, src=B, dst=A, seq=b.runtime._discovery_sequence._next)
    a.runtime.receive(ack)
    assert a.runtime.sessions[key].state.phase is Phase.CONNECTED


def test_failed_burst_and_ignored_actions_are_logged() -> None:
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    a.runtime.transmitted(False)
    assert any("burst failed" in what for _, what in a.runtime.log)
    assert "request" not in kinds(a)


def test_channels_requested_for_an_application_the_responder_lacks() -> None:
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = a.runtime.connect(B, (IM.app, ProfileRef(0x0100, 1)))
    sim.run(until_ms=sim.now_ms + 60_000)
    session = a.runtime.sessions[key]
    assert session.state.phase is Phase.CONNECTED and session.channels is not None
    assert session.channels.open_numbers() == [1]  # channel 2 refused with status 1
    request = session.state.request
    assert request is not None and request.channels[1] == ChannelRequest(ProfileRef(0x0100, 1), ())


def test_only_a_completed_burst_counts_as_sent() -> None:
    # A frame handed to the radio is not on the air until the adapter reports
    # the job completed: a failed, cancelled or cut burst tells no machine.
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    sid = a.runtime.sessions[key].session_id or 0
    posted: list[object] = []
    original = a.runtime._post
    a.runtime._post = lambda target, event: (posted.append(event), original(target, event))  # type: ignore[method-assign]
    frame = Frame(SessionHeader(FrameType.CALLSIGN_ID, sid, 9, False, False), CallsignId(A))
    for ok in (False, True):
        posted.clear()
        a.runtime._in_flight, a.runtime._transmitting = (frame,), True
        a.runtime.transmitted(ok)
        kinds_posted = {type(e) for e in posted}
        assert (FrameSent in kinds_posted, CallsignSent in kinds_posted) == (ok, ok)
    assert a.port.violations == []


def test_a_repeat_of_a_queued_frame_waits_as_one_copy() -> None:
    # Under a long duty-cycle hold, a SESSION_REQUEST retry finds its first copy
    # still queued: only one copy waits, and it goes out once the hold ends.
    sim = Simulation(11)
    a = runtime_station(sim, cfg_station(A), duty_fraction=0.001)  # 0.6 s per 10 minutes
    b = runtime_station(sim, cfg_station(B))
    a.runtime.start()
    b.runtime.start()
    sim.run(until_ms=130_000)
    a.runtime._tx.clear()
    a.runtime.connect(B, (IM.app,))
    sim.run(until_ms=sim.now_ms + 3 * 60_000)
    queued = [f for f, *_ in a.runtime._tx if f.header.type == FrameType.SESSION_REQUEST]
    assert len(queued) <= 1
    assert any("repeat of queued SESSION_REQUEST" in what for _, what in a.runtime.log)


def test_records_through_the_runtime() -> None:
    from pyrsos.state import Outcome, RecordDone

    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    rt = a.runtime
    assert rt.send_record(999, 1, b"x") is None  # no such session
    assert rt.send_record(key, 7, b"x") is None  # channel 7 is not open
    assert rt.send_record(key, 1, b"") is None  # refused: size
    assert rt.send_record(key, 1, b"first") == 0
    # The burst carrying it fails: the same frame is queued again (K02).
    frame = next(f for f, *_ in rt._tx if f.header.type == FrameType.RECORD_SINGLE)
    rt._tx.clear()
    rt._in_flight, rt._transmitting = (frame,), True
    rt.transmitted(False)
    assert any(f.body == frame.body for f, *_ in rt._tx) or rt._in_flight
    # The session ends: its outstanding record ends without a delivery report.
    rt.disconnect(key)
    sim.run(until_ms=sim.now_ms + 60_000)
    outcomes = [r for _, _, r in rt.record_results if isinstance(r, RecordDone)]
    assert outcomes and outcomes[-1].outcome in (Outcome.DELIVERY_UNKNOWN, Outcome.NOT_SENT)


def test_newest_record_acks_replace_queued_ones() -> None:
    from pyrsos.codec.frames import AckReceived, RecordAck
    from pyrsos.state import Acknowledge

    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    sid = a.runtime.sessions[key].session_id or 0
    rt = a.runtime
    rt._tx.clear()
    first = Frame(
        SessionHeader(FrameType.RECORD_ACK, sid, 0, False, False),
        RecordAck(9, (AckReceived(1, 0),)),
    )
    newer = Frame(
        SessionHeader(FrameType.RECORD_ACK, sid, 0, False, False),
        RecordAck(8, (AckReceived(1, 1),)),
    )
    rt._execute(("receiver", key), (Acknowledge((first,)),))
    rt._execute(("receiver", key), (Acknowledge((newer,)),))
    queued = [f.body for f, *_ in rt._tx if f.header.type == FrameType.RECORD_ACK]
    assert queued == [newer.body]  # one ACK waits: the newest (decision 0038)


def test_after_a_poll_the_peer_has_the_floor() -> None:
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    sid = a.runtime.sessions[key].session_id or 0
    rt = a.runtime
    polled = Frame(SessionHeader(FrameType.LINK_PROBE, sid, 50, False, True), LinkProbe(9, 0, 0))
    b.adapter.closed = True  # nobody answers
    rt._in_flight, rt._transmitting = (polled,), True
    rt.transmitted(True)
    held_from = rt.now()
    assert rt._floor_until == held_from + rt.cfg.poll_floor_ms
    rt.disconnect(key)  # a frame to send at once
    assert not rt._transmitting  # it waits for the floor
    sim.run(until_ms=sim.now_ms + rt.cfg.poll_floor_ms + 30_000)
    assert sent_disconnect(sim)


def sent_disconnect(sim: object) -> bool:
    return FrameType.DISCONNECT in tx_types(sim, A, 0)


def test_the_application_answer_reaches_the_receiver() -> None:
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    a.runtime.send_record(key, 1, b"answer me")
    sim.run(until_ms=sim.now_ms + 30_000)
    peer = b.runtime.session_for(a.runtime.sessions[key].session_id or 0)
    assert peer is not None and b.runtime.received_records
    b.runtime.answer_record(peer.key, 1, 0, accepted=False, reason=0x91)
    assert peer.receiver is not None and peer.receiver.held_bytes == 0


def test_a_cancelled_records_queued_frames_never_go_out() -> None:
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    rt = a.runtime
    rt.send_record(key, 1, bytes(2_000))  # nine fragments: one burst queued
    queued = [f for f, *_ in rt._tx if f.header.type == FrameType.RECORD_FRAGMENT]
    assert queued
    rt.cancel_record(key, 1, 0)
    left = [f.header.type for f, *_ in rt._tx]
    assert FrameType.RECORD_FRAGMENT not in left and FrameType.RECORD_CANCEL in left


def test_lanes_from_frame_kind_and_application_class() -> None:
    import dataclasses

    import pytest

    from pyrsos.codec.frames import RecordSingle
    from pyrsos.transport.runtime import Priority
    from pyrsos.transport.scheduler import Lane, Quality

    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    rt = a.runtime
    rt.cfg = dataclasses.replace(rt.cfg, priorities={IM.app: Priority.BULK})
    sid = rt.sessions[key].session_id or 0
    data = Frame(
        SessionHeader(FrameType.RECORD_SINGLE, sid, 0, False, False), RecordSingle(1, 0, b"x")
    )
    probe = Frame(SessionHeader(FrameType.LINK_PROBE, sid, 0, False, True), LinkProbe(1, 0, 0))
    # A retransmission takes its channel's class too (decision 0077); whether a frame
    # is one is marked on its queue entry, not by a lane of its own.
    assert rt._lane(data, key) == (Lane.BULK, (key, 1))
    assert rt._lane(probe, key) == (Lane.CONTROL, (key, -1))
    unknown = Frame(data.header, RecordSingle(9, 0, b"x"))
    assert rt._lane(unknown, key)[0] is Lane.NORMAL  # no such channel: normal
    rt.set_link_quality(Quality.POOR)
    assert rt._tx.quality is Quality.POOR
    with pytest.raises(ValueError):
        dataclasses.replace(rt.cfg, frames_per_burst=0)


def test_adapters_declare_a_valid_burst_size() -> None:
    import dataclasses

    import pytest

    from pyrsos.adapters.sim import profile

    caps = profile.capabilities()
    assert caps.frames_per_burst == 8  # Pyrsos-SIM (A.1)
    with pytest.raises(ValueError):
        dataclasses.replace(caps, frames_per_burst=0)
    with pytest.raises(ValueError):
        dataclasses.replace(caps, frames_per_burst=256)


def test_what_the_modem_may_know_of_a_frame() -> None:
    # Decision 0116: its session, whether it is data, whether it polls, and whether
    # the session has just lost its link. Nothing for frames of other stations.
    from pyrsos.link_api import LinkFrame

    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    sid = a.runtime.sessions[key].session_id or 0
    a.runtime.send_record(key, 1, b"short")
    sim.run(until_ms=sim.now_ms + 20_000)
    frames = [bytes.fromhex(r["frame"]) for r in sim.capture.records if r["dir"] == "tx"]
    seen = [a.runtime.link_frame(f) for f in frames]
    assert None in seen  # beacons
    assert LinkFrame(sid, data=True, polls=True) in seen
    assert LinkFrame(sid, data=False, polls=False) in seen
    assert all(x is None or x.session_id == sid for x in seen)
    record = frames[seen.index(LinkFrame(sid, data=True, polls=True))]
    a.runtime._robust_sessions.add(key)
    assert a.runtime.link_frame(record) == LinkFrame(sid, True, True, restart=True)
    assert a.runtime.link_frame(b"\x01junk") is None
    a.runtime.disconnect(key)
    sim.run(until_ms=sim.now_ms + 120_000)
    assert a.runtime.link_frame(record) is None


def test_what_a_station_keeps_in_memory_has_an_upper_limit() -> None:
    """Decision 0156: a gateway runs for months."""
    sim, a, _ = pair()
    rt = a.runtime
    for kept in (
        rt.notes,
        rt.log,
        rt.closed,
        rt.record_results,
        rt.received_records,
        rt.withdrawn_records,
        rt.received_datagrams,
    ):
        for _ in range(20_000):
            kept.append((0, 0, None))  # type: ignore[arg-type]
        assert len(kept) <= 2 * LINES


def test_a_station_not_heard_for_long_leaves_the_memory_with_its_measures() -> None:
    """Decision 0156: they were kept for as long as the program ran."""
    sim, a, _ = pair()
    rt = a.runtime
    rt._rx_measure = (12.0, 5, None)
    rt._heard("QK1A", rt.now())
    rt._rx_measure = None
    assert "QK1A" in rt._link_by_peer and "QK1A" in rt.presence._stations
    sim.run(until_ms=sim.now_ms + RETENTION_MS + 1_000)
    rt._heard("QK2B", rt.now())
    assert "QK1A" not in rt._link_by_peer and "QK1A" not in rt.presence._stations
    assert "QK2B" in rt.presence._stations


def test_a_session_that_ended_leaves_no_timers() -> None:
    """Decision 0156: each session left its timers' names behind."""
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    a.runtime.disconnect(key)
    sim.run(until_ms=sim.now_ms + 3_600_000)
    assert key not in a.runtime.sessions
    assert not [owner for owner, _ in a.runtime._timers if len(owner) > 1 and owner[1] == key]
