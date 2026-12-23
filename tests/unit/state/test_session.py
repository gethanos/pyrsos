# SPDX-License-Identifier: AGPL-3.0-or-later
"""Session machines: one test per row of spec 9.1 and 9.2, and 9.3 duplicates (T3.1).

Test names carry the table and row, so each row of the specification maps to
a named test (Guide 7.1, state-machine level).
"""

from dataclasses import replace

import pytest

from pyrsos.codec import (
    Disconnect,
    DisconnectAck,
    DiscoveryHeader,
    Frame,
    LinkProbe,
    LinkProbeReply,
    ProfileRef,
    QsyAccept,
    QsyCandidate,
    QsyCommitAck,
    QsyPropose,
    Resume,
    ResumeAck,
    SessionAccept,
    SessionHeader,
    SessionReject,
    SessionRequest,
)
from pyrsos.codec.frames import ChannelRequest, ChannelResult
from pyrsos.codec.registry import Capability, FrameType, ResumeCause, ResumeStatus
from pyrsos.state import (
    AcceptRequest,
    Action,
    BecomeResponder,
    CancelTimer,
    Connect,
    DeclineRequest,
    Delivered,
    DuplicateReceived,
    FrameNotSent,
    FrameReceived,
    FrameSent,
    Initiator,
    LinkLost,
    LocalDisconnect,
    Notify,
    Phase,
    QsyEnded,
    QsyOutcome,
    QsyStarted,
    QsyWanted,
    RecordsOutstanding,
    RequestRobustMode,
    Responder,
    SendFrame,
    SessionState,
    StartBackoff,
    StartQsy,
    StartTimer,
    StationConfig,
    Step,
    TimerFired,
    ToQsy,
    UnknownResume,
    UnknownResumeState,
)

ME, PEER = "SV1TEU", "QD1ABC"  # SV1TEU is higher than QD1ABC (spec 4.1)
SIM = ProfileRef(0x8001, 1)
IM = ChannelRequest(ProfileRef(0x0001, 1), ())
CAPS = Capability.DATAGRAM | Capability.QSY
SID = 0x3A7C51E2


def config(callsign: str = ME, links: tuple[ProfileRef, ...] = (SIM,)) -> StationConfig:
    return StationConfig(callsign, links, CAPS, 4096, 64)


INIT, RESP = Initiator(config()), Responder(config(PEER))
CONNECT = Connect(PEER, request_id=7, initiator_half=0x3A7C, link_offers=(SIM,), channels=(IM,))


def disc(src: str, dst: str, ftype: FrameType, body: object) -> FrameReceived:
    return FrameReceived(Frame(DiscoveryHeader(ftype, 1, src, dst), body))  # type: ignore[arg-type]


def sess(ftype: FrameType, body: object, responder: bool, sid: int = SID) -> FrameReceived:
    return FrameReceived(Frame(SessionHeader(ftype, sid, 1, responder, True), body))  # type: ignore[arg-type]


def accept_body(**kw: object) -> SessionAccept:
    base = SessionAccept(7, SID, Capability.DATAGRAM, 4096, 64, SIM, (ChannelResult(0, ()),), ())
    return replace(base, **kw)  # type: ignore[arg-type]


def sent(step: Step[SessionState]) -> list[Frame]:
    return [a.frame for a in step.actions if isinstance(a, SendFrame)]


def notes(step: Step[SessionState]) -> list[Notify]:
    return [a for a in step.actions if isinstance(a, Notify)]


def has(step: Step[SessionState], kind: type[Action]) -> bool:
    return any(isinstance(a, kind) for a in step.actions)


# Shared starting states, built by driving the machines from IDLE.


def request_sent() -> SessionState:
    return INIT.step(SessionState(), CONNECT, 0).state


def init_connected() -> SessionState:
    """Connected, with the first probe answered (the steady state)."""
    accept = disc(PEER, ME, FrameType.SESSION_ACCEPT, accept_body())
    state = INIT.step(request_sent(), accept, 100).state
    reply = LinkProbeReply(1, 0, 0, None, 64)  # answers the first probe (decision 0076)
    return INIT.step(state, sess(FrameType.LINK_PROBE_REPLY, reply, True), 100).state


def init_recovering() -> SessionState:
    return INIT.step(init_connected(), LinkLost(), 1_000).state


def request_received() -> SessionState:
    body = INIT.step(SessionState(), CONNECT, 0).actions[0]
    assert isinstance(body, SendFrame)
    return RESP.step(SessionState(), FrameReceived(body.frame), 0).state


def resp_accepted() -> SessionState:
    return RESP.step(request_received(), AcceptRequest(0x51E2, (ChannelResult(0, ()),)), 10).state


def resp_connected() -> SessionState:
    return RESP.step(
        resp_accepted(), sess(FrameType.LINK_PROBE, LinkProbe(1, 0, 0), False), 20
    ).state


# ------------------------------------------------------------------ 9.1


def test_9_1_row01_idle_local_request_sends_session_request() -> None:
    step = INIT.step(SessionState(), CONNECT, 0)
    assert step.state.phase is Phase.REQUEST_SENT
    (frame,) = sent(step)
    assert frame.header == DiscoveryHeader(FrameType.SESSION_REQUEST, 0, ME, PEER)
    assert frame.body == SessionRequest(7, 0x3A7C, CAPS, 4096, 64, (SIM,), (IM,), ())
    assert StartBackoff("request", 15_000, 3_000) in step.actions


def test_9_1_row02_valid_accept_connects_and_sends_first_session_frame() -> None:
    step = INIT.step(request_sent(), disc(PEER, ME, FrameType.SESSION_ACCEPT, accept_body()), 100)
    assert step.state.phase is Phase.CONNECTED and step.state.session_id == SID
    (probe,) = sent(step)
    assert probe.header == SessionHeader(
        FrameType.LINK_PROBE, SID, 0, False, True
    )  # spec 6.6, POLL
    assert CancelTimer("request") in step.actions
    assert notes(step) == [Notify("connected")]
    # It is a probe like any other: the wait starts when it is on the air (decision 0120).
    assert step.state.probes_unanswered == 1
    after = INIT.step(step.state, FrameSent(probe), 9_000)
    assert after.actions == (StartTimer("keepalive", 24_000),)


@pytest.mark.parametrize(
    "bad",
    [
        {"session_id": 0x12345678},  # initiator half not echoed
        {"session_id": 0x3A7C0000},  # responder half zero (X-SESSION-HALF-001)
        {"link": ProfileRef(0x8002, 1)},  # not offered (S05)
        {"capabilities": Capability.DATAGRAM | Capability.UTC_SYNCHRONIZED},  # not a subset
        {"channels": ()},  # channel count differs
    ],
)
def test_9_1_row03_invalid_accept_fails_locally_and_sends_nothing(bad: dict[str, object]) -> None:
    step = INIT.step(
        request_sent(), disc(PEER, ME, FrameType.SESSION_ACCEPT, accept_body(**bad)), 100
    )
    assert step.state.phase is Phase.CLOSED
    assert sent(step) == [] and notes(step) == [Notify("unsupported_feature")]


def test_9_1_row04_reject_reports_reason_and_retry_after() -> None:
    step = INIT.step(
        request_sent(), disc(PEER, ME, FrameType.SESSION_REJECT, SessionReject(7, 1, 120)), 50
    )
    assert step.state.phase is Phase.CLOSED and notes(step) == [Notify("rejected", 1, 120)]


def test_9_1_row05_timeout_with_retries_left_resends_the_same_request() -> None:
    state = request_sent()
    step = INIT.step(state, TimerFired("request", 7_000), 7_000)
    assert step.state.phase is Phase.REQUEST_SENT and step.state.attempts == 1
    (frame,) = sent(step)
    assert frame.body == state.request  # same Request ID (spec 6.3); new frame, new sequence
    assert StartBackoff("request", 15_000, 6_000) in step.actions  # backoff doubles


def test_9_1_row06_retry_limit_reports_failure() -> None:
    state, now = request_sent(), 0
    jitters = []
    for _ in range(4):
        now += 10_000
        step = INIT.step(state, TimerFired("request", now), now)
        state = step.state
        jitters += [a.jitter_ms for a in step.actions if isinstance(a, StartBackoff)]
    assert jitters == [6_000, 12_000, 24_000, 48_000]
    step = INIT.step(state, TimerFired("request", now + 70_000), now + 70_000)
    assert (
        step.state.phase is Phase.CLOSED and sent(step) == [] and notes(step) == [Notify("failed")]
    )


def test_9_1_row07_glare_lower_station_discards_the_incoming_request() -> None:
    low = Initiator(config(PEER))  # QD1ABC calling SV1TEU
    state = low.step(SessionState(), Connect(ME, 9, 0x1111, (SIM,)), 0).state
    incoming = disc(
        ME,
        PEER,
        FrameType.SESSION_REQUEST,
        SessionRequest(7, 0x3A7C, CAPS, 4096, 64, (SIM,), (), ()),
    )
    step = low.step(state, incoming, 10)
    assert step.state == state and step.actions == ()


def test_9_1_row08_glare_higher_station_becomes_responder() -> None:
    incoming = disc(
        PEER,
        ME,
        FrameType.SESSION_REQUEST,
        SessionRequest(9, 0x1111, CAPS, 4096, 64, (SIM,), (), ()),
    )
    step = INIT.step(request_sent(), incoming, 10)
    assert step.state.phase is Phase.CLOSED and sent(step) == []
    assert (
        BecomeResponder(incoming.frame) in step.actions and CancelTimer("request") in step.actions
    )


def test_9_1_row09_keepalive_sends_link_probe_with_poll() -> None:
    step = INIT.step(init_connected(), TimerFired("keepalive", 300_100), 300_100)
    (probe,) = sent(step)
    assert probe.header.poll and probe.body == LinkProbe(2, 0, 0)  # type: ignore[union-attr]
    # The reply is awaited for the probe wait (spec 8.2: unanswered probes count).
    assert step.state.phase is Phase.CONNECTED and step.state.probes_unanswered == 1
    after = INIT.step(step.state, FrameSent(probe), 300_200)
    assert after.actions == (StartTimer("keepalive", 315_200),)


def test_9_1_row10_link_lost_suspends_requests_robust_and_sends_resume() -> None:
    step = INIT.step(init_connected(), LinkLost(), 1_000)
    assert step.state.phase is Phase.LINK_RECOVERY and step.state.since_ms == 1_000
    assert has(step, RequestRobustMode) and CancelTimer("keepalive") in step.actions
    (resume,) = sent(step)
    assert resume.body == Resume(SID, ResumeCause.LINK_LOSS, 0)
    assert isinstance(resume.header, DiscoveryHeader)  # recovery uses the discovery envelope (8.3)


def qsy_negotiated() -> SessionState:
    return replace(init_connected(), accept=accept_body(capabilities=CAPS))


def test_9_1_row11_qsy_wanted_with_capability_hands_over_to_section_12() -> None:
    step = INIT.step(qsy_negotiated(), QsyWanted(), 5_000)
    assert step.state == qsy_negotiated() and has(step, StartQsy)  # the QSY machine quiesces
    started = INIT.step(step.state, QsyStarted(1), 6_000)  # it has proposed (decision 0101)
    assert started.state.phase is Phase.QSY and started.state.qsy_id == 1
    assert CancelTimer("keepalive") in started.actions and CancelTimer("silence") in started.actions
    back = INIT.step(started.state, QsyEnded(1, QsyOutcome.CONNECTED), 9_000)
    assert back.state.phase is Phase.CONNECTED
    failed = INIT.step(started.state, QsyEnded(1, QsyOutcome.RECOVERY), 9_000)
    assert failed.state.phase is Phase.LINK_RECOVERY  # spec 12.5
    assert INIT.step(started.state, LinkLost(), 9_000).state.phase is Phase.QSY  # QSY machine's
    no_qsy = replace(init_connected(), accept=accept_body(capabilities=Capability.DATAGRAM))
    refused = INIT.step(no_qsy, QsyWanted(), 5_000)
    assert refused.state.phase is Phase.CONNECTED and notes(refused) == [
        Notify("qsy_not_negotiated")
    ]


def test_9_1_row12_local_disconnect_sends_disconnect() -> None:
    step = INIT.step(init_connected(), LocalDisconnect(), 5_000)
    assert step.state.phase is Phase.DISCONNECTING
    (frame,) = sent(step)
    assert frame.body == Disconnect(1, ME) and frame.header.dir_responder is False  # type: ignore[union-attr]
    assert StartBackoff("disconnect", 15_000, 0) in step.actions


def test_9_1_row13_disconnect_received_is_acknowledged_and_closes() -> None:
    step = INIT.step(init_connected(), sess(FrameType.DISCONNECT, Disconnect(5, PEER), True), 5_000)
    assert step.state.phase is Phase.CLOSED
    (ack,) = sent(step)
    assert ack.body == DisconnectAck(5) and notes(step) == [Notify("disconnected", 5)]
    # L06: a DISCONNECT with another callsign is ignored.
    wrong = INIT.step(
        init_connected(), sess(FrameType.DISCONNECT, Disconnect(5, "QK1A"), True), 5_000
    )
    assert wrong.state.phase is Phase.CONNECTED and sent(wrong) == []


def test_9_1_row14_recovery_timer_resends_resume_within_budget() -> None:
    step = INIT.step(init_recovering(), TimerFired("recovery", 11_000), 11_000)
    assert step.state.attempts == 2 and len(sent(step)) == 1
    assert StartBackoff("recovery", 0, 20_000) in step.actions


def test_9_1_row15_resume_ack_or_session_frame_returns_to_connected() -> None:
    ok = disc(PEER, ME, FrameType.RESUME_ACK, ResumeAck(SID, ResumeStatus.RESUMED, 32))
    step = INIT.step(init_recovering(), ok, 15_000)
    assert step.state.phase is Phase.CONNECTED
    (probe,) = sent(step)
    assert probe.header.poll and notes(step) == [Notify("resumed")]  # type: ignore[union-attr]
    frame = sess(FrameType.LINK_PROBE_REPLY, object(), True)
    via_frame = INIT.step(init_recovering(), frame, 15_000)
    assert via_frame.state.phase is Phase.CONNECTED and Delivered(frame.frame) in via_frame.actions


@pytest.mark.parametrize("status", [ResumeStatus.UNKNOWN_SESSION, ResumeStatus.CLOSING])
def test_9_1_row16_resume_ack_1_or_2_closes_with_unconfirmed_records(status: ResumeStatus) -> None:
    ack = disc(PEER, ME, FrameType.RESUME_ACK, ResumeAck(SID, status, 0))
    step = INIT.step(init_recovering(), ack, 15_000)
    assert step.state.phase is Phase.CLOSED and notes(step) == [
        Notify("unconfirmed_records", int(status))
    ]


def test_9_1_row16_budget_exhausted_by_attempts_or_time() -> None:
    state, now = init_recovering(), 1_000
    for _ in range(7):  # attempts 2 to 8
        now += 1_000
        state = INIT.step(state, TimerFired("recovery", now), now).state
    assert state.attempts == 8
    step = INIT.step(state, TimerFired("recovery", now + 1), now + 1)
    assert step.state.phase is Phase.CLOSED and notes(step) == [Notify("unconfirmed_records")]
    late = INIT.step(init_recovering(), TimerFired("recovery", 181_000), 181_000)  # 180 s budget
    assert late.state.phase is Phase.CLOSED


def test_9_1_row17_disconnect_ack_or_retry_limit_closes() -> None:
    state = INIT.step(init_connected(), LocalDisconnect(), 5_000).state
    acked = INIT.step(state, sess(FrameType.DISCONNECT_ACK, DisconnectAck(1), True), 6_000)
    assert acked.state.phase is Phase.CLOSED
    for i in range(3):  # spec 9.4: 3 retries
        step = INIT.step(state, TimerFired("disconnect", 11_000 + i), 11_000 + i)
        assert len(sent(step)) == 1
        state = step.state
    final = INIT.step(state, TimerFired("disconnect", 99_000), 99_000)
    assert final.state.phase is Phase.CLOSED and sent(final) == []


# ------------------------------------------------------------------ 9.2


def test_9_2_row01_idle_request_validates_and_asks_policy() -> None:
    state = request_received()
    assert state.phase is Phase.REQUEST_RECEIVED and state.peer == ME
    step = RESP.step(SessionState(), disc(ME, PEER, FrameType.SESSION_REQUEST, state.request), 0)
    assert notes(step) == [Notify("request")] and StartTimer("operator", 60_000) in step.actions
    # Not addressed to this station: ignored.
    other = RESP.step(SessionState(), disc(ME, "QK1A", FrameType.SESSION_REQUEST, state.request), 0)
    assert other.state.phase is Phase.IDLE
    # No common link profile: REJECT reason 2 at once (S04).
    none = Responder(config(PEER, links=(ProfileRef(0x8002, 1),)))
    rejected = none.step(
        SessionState(), disc(ME, PEER, FrameType.SESSION_REQUEST, state.request), 0
    )
    assert rejected.state.phase is Phase.CLOSED and sent(rejected)[0].body == SessionReject(7, 2, 0)


def test_9_2_row02_accepted_sends_and_caches_accept() -> None:
    step = RESP.step(request_received(), AcceptRequest(0x51E2, (ChannelResult(0, ()),)), 10)
    assert step.state.phase is Phase.ACCEPTED
    (frame,) = sent(step)
    assert frame.header == DiscoveryHeader(FrameType.SESSION_ACCEPT, 0, PEER, ME)
    assert frame.body == SessionAccept(7, SID, CAPS, 4096, 64, SIM, (ChannelResult(0, ()),), ())
    assert step.state.accept == frame.body and StartTimer("idle", 120_010) in step.actions
    with pytest.raises(ValueError):
        RESP.step(request_received(), AcceptRequest(0, (ChannelResult(0, ()),)), 10)


def test_9_2_row03_declined_timeout_or_cannot_serve_rejects() -> None:
    declined = RESP.step(request_received(), DeclineRequest(8, 600), 10)
    assert declined.state.phase is Phase.CLOSED and sent(declined)[0].body == SessionReject(
        7, 8, 600
    )
    timeout = RESP.step(request_received(), TimerFired("operator", 60_000), 60_000)
    assert sent(timeout)[0].body == SessionReject(7, 4, 0)  # operator did not answer
    busy = RESP.step(request_received(), DeclineRequest(1), 10)  # S08: never silence
    assert sent(busy)[0].body == SessionReject(7, 1, 0)


def test_9_2_row04_duplicate_request_resends_cached_accept() -> None:
    state = resp_accepted()
    dup = disc(ME, PEER, FrameType.SESSION_REQUEST, state.request)
    step = RESP.step(state, dup, 50)
    assert step.state == state and [f.body for f in sent(step)] == [state.accept]
    assert not has(step, StartTimer)  # no timer restarts (spec 9.3)


def test_9_2_row05_first_initiator_session_frame_connects() -> None:
    frame = sess(FrameType.LINK_PROBE, LinkProbe(1, 0, 0), False)
    step = RESP.step(resp_accepted(), frame, 20)
    assert step.state.phase is Phase.CONNECTED and Delivered(frame.frame) in step.actions
    wrong_dir = RESP.step(resp_accepted(), sess(FrameType.LINK_PROBE, LinkProbe(1, 0, 0), True), 20)
    assert wrong_dir.state.phase is Phase.ACCEPTED  # spec 5.4 step 6: DIR must be the peer's role


def test_9_2_row06_idle_limit_closes_without_sending() -> None:
    step = RESP.step(resp_accepted(), TimerFired("idle", 120_010), 120_010)
    assert step.state.phase is Phase.CLOSED and sent(step) == []


def test_9_2_row07_link_lost_stays_passive() -> None:
    step = RESP.step(resp_connected(), LinkLost(), 1_000)
    assert step.state.phase is Phase.LINK_RECOVERY and sent(step) == []
    assert StartTimer("passive", 1_000 + 184_000) in step.actions  # spec 8.3, 9.4


def test_9_2_row08_resume_in_connected_is_answered() -> None:
    resume = disc(ME, PEER, FrameType.RESUME, Resume(SID, ResumeCause.LINK_LOSS, 0))
    step = RESP.step(resp_connected(), resume, 30)
    assert step.state.phase is Phase.CONNECTED
    assert [f.body for f in sent(step)] == [ResumeAck(SID, ResumeStatus.RESUMED, 64)]


def test_9_2_row09_local_disconnect() -> None:
    step = RESP.step(resp_connected(), LocalDisconnect(6), 30)
    assert step.state.phase is Phase.DISCONNECTING
    assert sent(step)[0].body == Disconnect(6, PEER) and sent(step)[0].header.dir_responder  # type: ignore[union-attr]


def test_9_2_row10_disconnect_received() -> None:
    step = RESP.step(resp_connected(), sess(FrameType.DISCONNECT, Disconnect(1, ME), False), 30)
    assert step.state.phase is Phase.CLOSED and sent(step)[0].body == DisconnectAck(1)


def test_9_2_row11_valid_resume_in_recovery_reconnects() -> None:
    state = RESP.step(resp_connected(), LinkLost(), 1_000).state
    resume = disc(ME, PEER, FrameType.RESUME, Resume(SID, ResumeCause.LINK_LOSS, 0))
    step = RESP.step(state, resume, 20_000)
    assert step.state.phase is Phase.CONNECTED and CancelTimer("passive") in step.actions
    assert [f.body for f in sent(step)] == [ResumeAck(SID, ResumeStatus.RESUMED, 64)]
    other = RESP.step(
        state, disc(ME, PEER, FrameType.RESUME, Resume(0x1234, ResumeCause.LINK_LOSS, 0)), 20_000
    )
    assert other.state.phase is Phase.LINK_RECOVERY  # another session's RESUME


def test_9_2_row12_other_initiator_frame_in_recovery_reconnects() -> None:
    state = RESP.step(resp_connected(), LinkLost(), 1_000).state
    frame = sess(FrameType.LINK_PROBE, LinkProbe(9, 0, 0), False)
    step = RESP.step(state, frame, 20_000)
    assert step.state.phase is Phase.CONNECTED and Delivered(frame.frame) in step.actions


def test_9_2_row13_passive_deadline_closes() -> None:
    state = RESP.step(resp_connected(), LinkLost(), 1_000).state
    step = RESP.step(state, TimerFired("passive", 185_000), 185_000)
    assert step.state.phase is Phase.CLOSED and sent(step) == []


def test_9_2_row14_disconnect_ack_or_retry_limit_closes() -> None:
    state = RESP.step(resp_connected(), LocalDisconnect(), 30).state
    assert (
        RESP.step(state, sess(FrameType.DISCONNECT_ACK, DisconnectAck(1), False), 40).state.phase
        is Phase.CLOSED
    )
    for i in range(3):
        state = RESP.step(state, TimerFired("disconnect", 100 + i), 100 + i).state
    assert RESP.step(state, TimerFired("disconnect", 999), 999).state.phase is Phase.CLOSED


# ------------------------------------------------------- 9.3 duplicates


def test_9_3_duplicate_request_after_reject_gets_the_cached_reject() -> None:
    state = RESP.step(request_received(), DeclineRequest(4), 10).state
    dup = disc(ME, PEER, FrameType.SESSION_REQUEST, state.request)
    step = RESP.step(state, dup, 20)
    assert [f.body for f in sent(step)] == [SessionReject(7, 4, 0)]
    expired = RESP.step(state, TimerFired("cache", 120_010), 120_010).state
    assert RESP.step(expired, dup, 120_020).actions == ()


def test_9_3_duplicate_resume_gets_the_same_ack_without_timer_restart() -> None:
    state = RESP.step(resp_connected(), LinkLost(), 1_000).state
    resume = disc(ME, PEER, FrameType.RESUME, Resume(SID, ResumeCause.LINK_LOSS, 0))
    first = RESP.step(state, resume, 20_000)
    second = RESP.step(first.state, resume, 20_500)
    assert sent(first) == sent(second) and not has(second, StartTimer)


def test_9_3_duplicate_disconnect_is_acknowledged_again() -> None:
    disconnect = sess(FrameType.DISCONNECT, Disconnect(1, ME), False)
    closed = RESP.step(resp_connected(), disconnect, 30).state
    again = RESP.step(closed, disconnect, 40)
    assert [f.body for f in sent(again)] == [DisconnectAck(1)] and again.state == closed
    init_closed = INIT.step(
        init_connected(), sess(FrameType.DISCONNECT, Disconnect(5, PEER), True), 50
    ).state
    assert [
        f.body
        for f in sent(
            INIT.step(init_closed, sess(FrameType.DISCONNECT, Disconnect(5, PEER), True), 60)
        )
    ] == [DisconnectAck(5)]


def test_9_3_duplicate_request_while_the_operator_decides_changes_nothing() -> None:
    state = request_received()
    step = RESP.step(state, disc(ME, PEER, FrameType.SESSION_REQUEST, state.request), 5)
    assert step.state == state and step.actions == ()


# ---------------------------------------------------- frames for others


def test_frames_from_other_stations_sessions_or_requests_are_ignored() -> None:
    state = request_sent()
    for event in (
        disc("QK1A", ME, FrameType.SESSION_ACCEPT, accept_body()),  # another station
        disc(PEER, ME, FrameType.SESSION_ACCEPT, accept_body(request_id=8)),  # another request
        disc(PEER, ME, FrameType.SESSION_REJECT, SessionReject(8, 1, 0)),
        disc(PEER, ME, FrameType.RESUME_ACK, ResumeAck(SID, ResumeStatus.RESUMED, 0)),
        sess(FrameType.LINK_PROBE, LinkProbe(1, 0, 0), True),
        LinkLost(),
    ):
        assert INIT.step(state, event, 10) == Step(state)
    conn = init_connected()
    assert INIT.step(
        conn, sess(FrameType.LINK_PROBE, LinkProbe(1, 0, 0), True, sid=0x1), 10
    ) == Step(conn)
    assert INIT.step(conn, Connect(PEER, 1, 1, (SIM,)), 10) == Step(conn)
    rec = init_recovering()
    other = disc(PEER, ME, FrameType.RESUME_ACK, ResumeAck(0x99, ResumeStatus.RESUMED, 0))
    assert INIT.step(rec, other, 10) == Step(rec) and INIT.step(rec, LinkLost(), 10) == Step(rec)
    closed = replace(conn, phase=Phase.CLOSED)
    assert INIT.step(closed, LinkLost(), 10) == Step(closed)
    assert INIT.step(SessionState(), LinkLost(), 0) == Step(SessionState())
    assert RESP.step(SessionState(), LinkLost(), 0) == Step(SessionState())
    assert (
        RESP.step(
            SessionState(), sess(FrameType.LINK_PROBE, LinkProbe(1, 0, 0), False), 0
        ).state.phase
        is Phase.IDLE
    )
    for st in (resp_accepted(), resp_connected()):
        assert RESP.step(st, LinkLost() if st.phase is Phase.ACCEPTED else QsyWanted(), 10) == Step(
            st
        )
        assert RESP.step(
            st, disc("QK1A", PEER, FrameType.RESUME, Resume(SID, ResumeCause.LINK_LOSS, 0)), 10
        ) == Step(st)
    recovering = RESP.step(resp_connected(), LinkLost(), 1_000).state
    assert RESP.step(recovering, QsyWanted(), 10) == Step(recovering)
    disconnecting = RESP.step(resp_connected(), LocalDisconnect(), 30).state
    assert RESP.step(disconnecting, LinkLost(), 40) == Step(disconnecting)
    both = RESP.step(disconnecting, sess(FrameType.DISCONNECT, Disconnect(1, ME), False), 40)
    assert both.state.phase is Phase.CLOSED and sent(both)[0].body == DisconnectAck(1)
    assert RESP.step(request_received(), LinkLost(), 1) == Step(request_received())
    rej_closed = RESP.step(request_received(), DeclineRequest(4), 10).state
    assert RESP.step(rej_closed, LinkLost(), 20) == Step(rej_closed)
    qsy = INIT.step(qsy_negotiated(), QsyStarted(1), 5_000).state
    assert qsy.phase is Phase.QSY
    assert INIT.step(qsy, sess(FrameType.LINK_PROBE, LinkProbe(1, 0, 0), False), 10) == Step(qsy)


def test_remaining_frames_that_change_nothing() -> None:
    rec = init_recovering()
    beacon_like = disc("QK1A", ME, FrameType.SESSION_REJECT, SessionReject(1, 1, 0))
    assert INIT.step(rec, beacon_like, 10) == Step(rec)
    conn = resp_connected()
    assert RESP.step(conn, beacon_like, 10) == Step(conn)
    disconnecting = INIT.step(init_connected(), LocalDisconnect(), 5_000).state
    probe = sess(FrameType.LINK_PROBE, LinkProbe(3, 0, 0), True)
    assert INIT.step(disconnecting, probe, 5_100) == Step(disconnecting)
    foreign = replace(SessionState(), phase=Phase.REQUEST_SENT)  # not a responder phase
    assert RESP.step(foreign, LinkLost(), 0) == Step(foreign)


def test_connected_stations_pass_session_frames_on() -> None:
    to_resp = sess(FrameType.RECORD_SINGLE, object(), False)
    step = RESP.step(resp_connected(), to_resp, 40)
    assert step.state == resp_connected()
    assert step.actions == (StartTimer("silence", 40 + 900_000), Delivered(to_resp.frame))
    to_init = sess(FrameType.RECORD_SINGLE, object(), True)
    step = INIT.step(init_connected(), to_init, 40)
    assert step.actions == (StartTimer("keepalive", 300_040), Delivered(to_init.frame))


# ----------------------------------------------------- liveness (spec 8.2)


def test_initiator_declares_loss_after_three_unanswered_probes() -> None:
    state, now = init_connected(), 300_100
    for n in range(1, 4):
        step = INIT.step(state, TimerFired("keepalive", now), now)
        assert step.state.probes_unanswered == n and len(sent(step)) == 1
        now += 40_000  # in the queue all this time
        state = INIT.step(step.state, FrameSent(*sent(step)), now).state
        assert state.probe_queued is None
        now += 15_000
    step = INIT.step(state, TimerFired("keepalive", now), now)
    assert step.state.phase is Phase.LINK_RECOVERY and notes(step)[-1] == Notify("link_lost")
    reply = LinkProbeReply(state.probe_id, 0, 0, None, 64)
    answered = INIT.step(state, sess(FrameType.LINK_PROBE_REPLY, reply, True), now)
    assert answered.state.probes_unanswered == 0


def test_the_wait_for_a_probes_reply_starts_when_its_job_ends() -> None:
    # Decision 0120: a probe that waits for the channel is not an unanswered one yet.
    step = INIT.step(init_connected(), TimerFired("keepalive", 300_100), 300_100)
    (probe,) = sent(step)
    assert StartTimer("keepalive", 1_200_100) in step.actions  # no wait for a reply yet
    other = sess(FrameType.LINK_PROBE, LinkProbe(1, 0, 0), False).frame
    for event in (FrameSent(), FrameSent(other), FrameNotSent(other)):
        assert INIT.step(step.state, event, 320_000) == Step(step.state)
    for ended in (FrameSent(probe), FrameNotSent(probe)):  # sent, or dropped: a try
        after = INIT.step(step.state, ended, 340_000)
        assert after.actions == (StartTimer("keepalive", 355_000),)
        again = INIT.step(after.state, TimerFired("keepalive", 355_000), 355_000)
        assert again.state.probes_unanswered == 2 and len(sent(again)) == 1
    # A job that never ends must not keep the session for ever (spec 14.3 invariant 1).
    stuck = INIT.step(step.state, TimerFired("keepalive", 1_200_100), 1_200_100)
    assert stuck.state.phase is Phase.LINK_RECOVERY
    # A reply to an earlier probe while this one still waits: the link is alive.
    reply = LinkProbeReply(2, 0, 0, None, 64)
    alive = INIT.step(step.state, sess(FrameType.LINK_PROBE_REPLY, reply, True), 330_000).state
    assert (alive.probes_unanswered, alive.probe_queued) == (0, None)
    assert INIT.step(alive, FrameSent(probe), 340_000).actions == (
        StartTimer("keepalive", 640_000),
    )


def test_sending_restarts_the_idle_keepalive_unless_a_reply_is_awaited() -> None:
    assert INIT.step(init_connected(), FrameSent(), 50_000).actions == (
        StartTimer("keepalive", 350_000),
    )
    waiting = INIT.step(init_connected(), TimerFired("keepalive", 300_100), 300_100).state
    assert INIT.step(waiting, FrameSent(), 300_200) == Step(waiting)


def test_records_outstanding_use_the_shorter_silence() -> None:
    on = INIT.step(init_connected(), RecordsOutstanding(True), 1_000)
    assert on.state.outstanding and on.actions == (StartTimer("silence", 121_000),)
    assert INIT.step(on.state, RecordsOutstanding(True), 2_000).actions == ()
    reply = LinkProbeReply(on.state.probe_id, 0, 0, None, 64)
    answer = INIT.step(on.state, sess(FrameType.LINK_PROBE_REPLY, reply, True), 5_000)
    assert StartTimer("silence", 125_000) in answer.actions
    lost = INIT.step(on.state, TimerFired("silence", 121_000), 121_000)
    assert lost.state.phase is Phase.LINK_RECOVERY
    off = INIT.step(on.state, RecordsOutstanding(False), 3_000)
    assert off.actions == (CancelTimer("silence"),)
    idle = INIT.step(request_sent(), RecordsOutstanding(True), 0)
    assert idle.state.outstanding and idle.actions == ()


def test_responder_silence_timeout_and_probe_replies() -> None:
    state = resp_connected()
    lost = RESP.step(state, TimerFired("silence", 900_020), 900_020)
    assert lost.state.phase is Phase.LINK_RECOVERY and CancelTimer("silence") in lost.actions
    probe = sess(FrameType.LINK_PROBE, LinkProbe(9, 0, 0), False)
    step = RESP.step(state, probe, 100)
    assert LinkProbeReply(9, 0, 0, None, 64) in [f.body for f in sent(step)]
    dup = RESP.step(step.state, DuplicateReceived(probe.frame), 200)
    assert [f.body for f in sent(dup)] == [LinkProbeReply(9, 0, 0, None, 64)]  # cached, spec 9.3
    other = DuplicateReceived(sess(FrameType.LINK_PROBE, LinkProbe(8, 0, 0), False).frame)
    assert RESP.step(step.state, other, 200).actions == ()
    busy = RESP.step(state, RecordsOutstanding(True), 300)
    assert busy.actions == (StartTimer("silence", 120_300),)
    assert RESP.step(request_received(), RecordsOutstanding(True), 0).actions == ()


def test_unknown_resume_is_answered_at_most_every_10_s_per_source() -> None:
    station = UnknownResume(PEER)
    resume = disc(ME, PEER, FrameType.RESUME, Resume(SID, ResumeCause.LINK_LOSS, 0)).frame
    first = station.handle(UnknownResumeState(), resume, 0, ())
    assert [f.body for f in sent(first)] == [ResumeAck(SID, ResumeStatus.UNKNOWN_SESSION, 0)]  # type: ignore[arg-type]
    assert station.handle(first.state, resume, 9_999, ()).actions == ()
    assert len(station.handle(first.state, resume, 10_000, ()).actions) == 1
    assert (
        station.handle(UnknownResumeState(), resume, 0, (SID,)).actions == ()
    )  # held: the session answers
    to_other = disc(ME, "QK1A", FrameType.RESUME, Resume(SID, ResumeCause.LINK_LOSS, 0)).frame
    assert station.handle(UnknownResumeState(), to_other, 0, ()).actions == ()
    probe = sess(FrameType.LINK_PROBE, LinkProbe(1, 0, 0), False).frame
    assert station.handle(UnknownResumeState(), probe, 0, ()).actions == ()


def test_either_side_can_poll_with_a_probe_and_the_initiator_answers() -> None:
    from pyrsos.state import ProbeNow

    init = INIT.step(init_connected(), ProbeNow(), 500)
    (probe,) = sent(init)
    assert probe.header.poll and isinstance(probe.body, LinkProbe)  # type: ignore[union-attr]
    assert init.state.probes_unanswered == 0  # a status poll is not a keepalive probe
    resp = RESP.step(resp_connected(), ProbeNow(), 500)
    (rprobe,) = sent(resp)
    assert rprobe.header.dir_responder and rprobe.header.poll  # type: ignore[union-attr]
    answered = INIT.step(
        init_connected(), sess(FrameType.LINK_PROBE, LinkProbe(7, 0, 0), True), 600
    )
    assert [f.body for f in sent(answered)] == [LinkProbeReply(7, 0, 0, None, 64)]


def test_a_request_withdrawn_before_any_answer_closes_and_sends_nothing() -> None:
    # Decision 0046: the application gives up while the request is unanswered.
    step = INIT.step(request_sent(), LocalDisconnect(1), 1_000)
    assert step.state.phase is Phase.CLOSED and sent(step) == []
    assert [n.kind for n in notes(step)] == ["cancelled"]
    assert CancelTimer("request") in step.actions
    late = INIT.step(step.state, disc(PEER, ME, FrameType.SESSION_ACCEPT, accept_body()), 2_000)
    assert late.state == step.state and late.actions == ()  # an answer now changes nothing


# ------------------------------------------------------- decision 0076


def test_an_older_probes_duplicate_still_gets_its_own_reply() -> None:
    # Spec 8.1, 9.3: replies are kept per probe, not only the latest (finding 85).
    from pyrsos.state import DuplicateReceived

    state = resp_connected()  # answered probe 1
    state = RESP.step(state, sess(FrameType.LINK_PROBE, LinkProbe(2, 0, 0), False), 30).state
    old = DuplicateReceived(sess(FrameType.LINK_PROBE, LinkProbe(1, 0, 0), False).frame)
    step = RESP.step(state, old, 40)
    assert [f.body for f in sent(step)] == [LinkProbeReply(1, 0, 0, None, 64)]
    assert not [a for a in step.actions if isinstance(a, StartTimer)]  # nothing moves
    unknown = DuplicateReceived(sess(FrameType.LINK_PROBE, LinkProbe(9, 0, 0), False).frame)
    assert RESP.step(state, unknown, 50).actions == ()


def test_only_a_reply_to_an_awaited_probe_answers_it() -> None:
    # Spec 8.1: a reply to an unknown or expired probe changes nothing; three
    # unanswered probes still mean the link is lost (finding 86).
    state, now = init_connected(), 300_100
    state = INIT.step(state, TimerFired("keepalive", now), now).state  # probe 2 out
    assert state.probes_unanswered == 1
    stale = LinkProbeReply(1, 0, 0, None, 64)  # the reply to probe 1, delayed
    late = INIT.step(state, sess(FrameType.LINK_PROBE_REPLY, stale, True), now + 100)
    assert late.state == state and late.actions == ()
    data = INIT.step(state, sess(FrameType.RECORD_SINGLE, object(), True), now + 200)
    assert data.state.probes_unanswered == 1  # traffic does not answer a probe
    assert not [a for a in data.actions if isinstance(a, StartTimer) and a.name == "keepalive"]
    good = LinkProbeReply(state.probe_id, 0, 0, None, 64)
    answered = INIT.step(state, sess(FrameType.LINK_PROBE_REPLY, good, True), now + 300)
    assert answered.state.probes_unanswered == 0


def test_a_disconnect_repeat_after_the_close_is_answered_again() -> None:
    # Spec 8.5, 9.3: a link-layer repeat of DISCONNECT, which the anti-replay window
    # reports as a duplicate, still gets DISCONNECT_ACK after the close (finding 87).
    from pyrsos.state import DuplicateReceived

    bye = sess(FrameType.DISCONNECT, Disconnect(1, ME), False)  # from the initiator
    closed = RESP.step(resp_connected(), bye, 50)
    assert closed.state.phase is Phase.CLOSED
    again = RESP.step(closed.state, DuplicateReceived(bye.frame), 60)
    assert [f.body for f in sent(again)] == [DisconnectAck(1)]


# ---------------------------------------------- QSY hand-off (decision 0101)


def init_qsy(tid: int = 1) -> SessionState:
    return INIT.step(qsy_negotiated(), QsyStarted(tid), 5_000).state


def resp_qsy(tid: int = 1) -> SessionState:
    return RESP.step(resp_connected(), QsyStarted(tid), 5_000).state


def test_qsy_initiator_ends_connected_without_a_move_restarts_keepalive() -> None:
    step = INIT.step(init_qsy(), QsyEnded(1, QsyOutcome.CONNECTED), 9_000)
    assert step.state.phase is Phase.CONNECTED and sent(step) == []
    assert StartTimer("keepalive", 9_000 + 300_000) in step.actions


def test_qsy_initiator_ends_connected_moved_polls_at_once() -> None:
    """Decision 0101 point 15: the first frame after the rendezvous."""
    state = init_qsy()
    step = INIT.step(state, QsyEnded(1, QsyOutcome.CONNECTED, moved=True), 70_000)
    assert step.state.phase is Phase.CONNECTED
    (probe,) = sent(step)
    assert probe.body == LinkProbe(state.probe_id + 1, 0, 0)
    assert isinstance(probe.header, SessionHeader) and probe.header.poll


@pytest.mark.parametrize("outcome", [QsyOutcome.RECOVERY, QsyOutcome.STRANDED])
def test_qsy_initiator_failed_rendezvous_resumes_with_cause_1(outcome: QsyOutcome) -> None:
    """Spec 12.5, decision 0102 point 5: every RESUME carries cause 1 and the ID."""
    step = INIT.step(init_qsy(3), QsyEnded(3, outcome), 130_000)
    assert step.state.phase is Phase.LINK_RECOVERY
    (resume,) = sent(step)
    assert resume.body == Resume(SID, ResumeCause.QSY_FAILURE, 3)
    again = INIT.step(step.state, TimerFired("recovery", 140_000), 140_000)
    assert sent(again)[0].body == Resume(SID, ResumeCause.QSY_FAILURE, 3)
    ack = disc(PEER, ME, FrameType.RESUME_ACK, ResumeAck(SID, ResumeStatus.RESUMED, 64))
    resumed = INIT.step(again.state, ack, 141_000).state
    later = INIT.step(resumed, LinkLost(), 200_000)  # a later loss is an ordinary one
    assert sent(later)[0].body == Resume(SID, ResumeCause.LINK_LOSS, 0)


def test_qsy_end_of_another_transaction_is_ignored() -> None:
    state = init_qsy(2)
    assert INIT.step(state, QsyEnded(1, QsyOutcome.CONNECTED), 9_000) == Step(state)
    resp = resp_qsy(2)
    assert RESP.step(resp, QsyEnded(1, QsyOutcome.RECOVERY), 9_000) == Step(resp)


def test_qsy_phase_hands_frames_and_duplicates_to_the_qsy_machine() -> None:
    accept = sess(FrameType.QSY_ACCEPT, QsyAccept(1, 0), True)
    step = INIT.step(init_qsy(), accept, 6_000)
    assert step.state == init_qsy() and step.actions == (ToQsy(accept.frame),)
    dup = DuplicateReceived(accept.frame)
    assert INIT.step(init_qsy(), dup, 6_000).actions == (ToQsy(accept.frame, duplicate=True),)
    probe = sess(FrameType.LINK_PROBE, LinkProbe(4, 1, 0), False)
    step = RESP.step(resp_qsy(), probe, 60_000)
    assert step.actions == (ToQsy(probe.frame),)  # the QSY machine answers it
    assert not has(step, Delivered)


def test_qsy_frames_while_connected_go_to_the_qsy_machine() -> None:
    propose = sess(FrameType.QSY_PROPOSE, QsyPropose(1, 150, (QsyCandidate(7_150_000, 1),)), False)
    step = RESP.step(resp_connected(), propose, 3_000)
    assert ToQsy(propose.frame) in step.actions and not has(step, Delivered)
    assert StartTimer("silence", 3_000 + 900_000) in step.actions  # a frame heard
    dup = RESP.step(resp_connected(), DuplicateReceived(propose.frame), 3_000)
    assert dup.actions == (ToQsy(propose.frame, duplicate=True),)
    ack = sess(FrameType.QSY_COMMIT_ACK, QsyCommitAck(1, 0), True)
    late = INIT.step(init_connected(), ack, 3_000)
    assert ToQsy(ack.frame) in late.actions and not has(late, Delivered)
    late_dup = INIT.step(init_connected(), DuplicateReceived(ack.frame), 3_000)
    assert late_dup.actions == (ToQsy(ack.frame, duplicate=True),)


def test_qsy_received_disconnect_closes_at_once_with_ack() -> None:
    """Decision 0101 point 18: no move; the QSY machine is abandoned by the runtime."""
    for machine, state, from_resp in ((INIT, init_qsy(), True), (RESP, resp_qsy(), False)):
        bye = sess(FrameType.DISCONNECT, Disconnect(1, PEER if from_resp else ME), from_resp)
        step = machine.step(state, bye, 7_000)
        assert step.state.phase is Phase.CLOSED
        assert [f.body for f in sent(step)] == [DisconnectAck(1)]
        assert not has(step, ToQsy)


def test_qsy_local_disconnect_waits_for_the_end_of_the_transaction() -> None:
    held = INIT.step(init_qsy(), LocalDisconnect(), 7_000)
    assert held.state.phase is Phase.QSY and held.actions == ()  # never sent in Phase.QSY
    step = INIT.step(held.state, QsyEnded(1, QsyOutcome.CONNECTED, moved=True), 70_000)
    assert step.state.phase is Phase.DISCONNECTING
    assert [f.body for f in sent(step)] == [Disconnect(1, ME)]
    resp = RESP.step(resp_qsy(), LocalDisconnect(), 7_000).state
    step = RESP.step(resp, QsyEnded(1, QsyOutcome.CONNECTED), 70_000)
    assert step.state.phase is Phase.DISCONNECTING
    assert [f.body for f in sent(step)] == [Disconnect(1, PEER)]


def test_qsy_local_disconnect_goes_out_through_recovery() -> None:
    held = INIT.step(init_qsy(), LocalDisconnect(), 7_000).state
    recovering = INIT.step(held, QsyEnded(1, QsyOutcome.RECOVERY), 130_000)
    assert [f.body for f in sent(recovering)] == [Resume(SID, ResumeCause.QSY_FAILURE, 1)]
    ack = disc(PEER, ME, FrameType.RESUME_ACK, ResumeAck(SID, ResumeStatus.RESUMED, 64))
    step = INIT.step(recovering.state, ack, 131_000)
    assert step.state.phase is Phase.DISCONNECTING
    assert [f.body for f in sent(step)] == [Disconnect(1, ME)]
    resp = RESP.step(resp_qsy(), LocalDisconnect(), 7_000).state
    resp = RESP.step(resp, QsyEnded(1, QsyOutcome.RECOVERY), 130_000).state
    resume = disc(ME, PEER, FrameType.RESUME, Resume(SID, ResumeCause.QSY_FAILURE, 1))
    step = RESP.step(resp, resume, 131_000)
    assert step.state.phase is Phase.DISCONNECTING
    assert [f.body for f in sent(step)] == [
        ResumeAck(SID, ResumeStatus.RESUMED, 64),
        Disconnect(1, PEER),
    ]


def test_qsy_responder_ends_connected_or_waits_passively() -> None:
    back = RESP.step(resp_qsy(), QsyEnded(1, QsyOutcome.CONNECTED, moved=True), 70_000)
    assert back.state.phase is Phase.CONNECTED
    assert StartTimer("silence", 70_000 + 900_000) in back.actions and sent(back) == []
    for outcome in (QsyOutcome.RECOVERY, QsyOutcome.STRANDED):
        step = RESP.step(resp_qsy(), QsyEnded(1, outcome), 130_000)
        assert step.state.phase is Phase.LINK_RECOVERY and sent(step) == []
        assert StartTimer("passive", 130_000 + 184_000) in step.actions


def test_qsy_responder_accepts_resume_cause_1_only_for_its_transaction() -> None:
    """Spec 12.5, Q03: whether or not it moved."""
    connected_after = RESP.step(resp_qsy(4), QsyEnded(4, QsyOutcome.CONNECTED), 130_000).state
    recovering = RESP.step(resp_qsy(4), QsyEnded(4, QsyOutcome.RECOVERY), 130_000).state
    for state in (connected_after, recovering):
        ours = RESP.step(
            state,
            disc(ME, PEER, FrameType.RESUME, Resume(SID, ResumeCause.QSY_FAILURE, 4)),
            131_000,
        )
        assert [f.body for f in sent(ours)] == [ResumeAck(SID, ResumeStatus.RESUMED, 64)]
        other = disc(ME, PEER, FrameType.RESUME, Resume(SID, ResumeCause.QSY_FAILURE, 5))
        assert RESP.step(state, other, 131_000) == Step(state)
    never = disc(ME, PEER, FrameType.RESUME, Resume(SID, ResumeCause.QSY_FAILURE, 1))
    assert RESP.step(resp_connected(), never, 131_000) == Step(resp_connected())


def test_qsy_propose_received_while_disconnecting_is_ignored() -> None:
    """Decision 0101 point 18: a station that sent DISCONNECT never evaluates a PROPOSE
    that crosses it, so it cannot accept one."""
    propose = sess(FrameType.QSY_PROPOSE, QsyPropose(1, 150, (QsyCandidate(7_150_000, 1),)), False)
    disconnecting = RESP.step(resp_connected(), LocalDisconnect(), 3_000).state
    assert disconnecting.phase is Phase.DISCONNECTING
    assert RESP.step(disconnecting, propose, 3_500) == Step(disconnecting)
    assert RESP.step(disconnecting, DuplicateReceived(propose.frame), 3_500) == Step(disconnecting)
    accept = sess(FrameType.QSY_ACCEPT, QsyAccept(1, 0), True)
    init_disc = INIT.step(init_connected(), LocalDisconnect(), 3_000).state
    assert INIT.step(init_disc, accept, 3_500) == Step(init_disc)
