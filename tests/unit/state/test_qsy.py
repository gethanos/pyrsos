# SPDX-License-Identifier: AGPL-3.0-or-later
"""QSY machines: one test per row of decision 0101's tables, with 0102 (T6.4).

Test names carry the side and the state, so each row maps to a named test
(Guide 7.1, state-machine level).
"""

from dataclasses import replace
from types import MappingProxyType

import pytest

from pyrsos.adapters.sim import profile as sim_profile
from pyrsos.codec import (
    Frame,
    LinkProbe,
    LinkProbeReply,
    QsyAccept,
    QsyCandidate,
    QsyCommit,
    QsyCommitAck,
    QsyPropose,
    QsyReject,
    SessionHeader,
    encode_frame,
)
from pyrsos.codec.frames import Body
from pyrsos.codec.registry import FrameType, QsyRejectReason
from pyrsos.sim.station import PTT_ON_MS
from pyrsos.state import (
    Abandon,
    Action,
    CancelTimer,
    Decided,
    DuplicateReceived,
    FrameNotSent,
    FrameReceived,
    FrameSent,
    MoveRequested,
    Notify,
    Proposed,
    QsyBegins,
    QsyConfig,
    QsyFinished,
    QsyInitiator,
    QsyOutcome,
    QsyPhase,
    QsyResponder,
    QsyState,
    Quiesce,
    Quiesced,
    Retune,
    RetuneDone,
    SendCommit,
    SendFrame,
    StartTimer,
    Step,
    TimerFired,
    check_candidate,
    choose,
    next_transition_id,
)

SID = 0x3A7C
DISCOVERY = 7_100_000
BAND = (7_000_000, 7_200_000)
OTHER_BAND = (7_250_000, 7_300_000)
CFG = QsyConfig(
    discovery_hz=DISCOVERY,
    passband_hz=(300, 2_700),
    credit=4,
    reachable_hz=(BAND, OTHER_BAND),
    authorized=frozenset({1}),
    bands_hz=MappingProxyType({1: (BAND, OTHER_BAND)}),
)
C1 = QsyCandidate(7_150_000, 1)
C2 = QsyCandidate(7_160_000, 1)
UNREACHABLE = QsyCandidate(14_100_000, 1)
NOT_PERMITTED = QsyCandidate(7_150_000, 9)
CROSS_BAND = QsyCandidate(7_260_000, 1)
INIT = QsyInitiator(CFG)
RESP = QsyResponder(CFG)
TYPES = {
    QsyPropose: FrameType.QSY_PROPOSE,
    QsyAccept: FrameType.QSY_ACCEPT,
    QsyReject: FrameType.QSY_REJECT,
    QsyCommit: FrameType.QSY_COMMIT,
    QsyCommitAck: FrameType.QSY_COMMIT_ACK,
    LinkProbe: FrameType.LINK_PROBE,
    LinkProbeReply: FrameType.LINK_PROBE_REPLY,
}


def frame(body: Body, from_responder: bool, sid: int = SID) -> Frame:
    return Frame(SessionHeader(TYPES[type(body)], sid, 0, from_responder, False), body)


def from_resp(body: Body) -> FrameReceived:
    return FrameReceived(frame(body, True))


def from_init(body: Body) -> FrameReceived:
    return FrameReceived(frame(body, False))


def proposal(body: QsyPropose, sole: bool = True, dial: int = DISCOVERY) -> Proposed:
    return Proposed(frame(body, False), dial, sole)


def fired(name: str, tid: int, now: int) -> TimerFired:
    return TimerFired(f"qsy-{name}-{tid}", now)


def sent(step: Step[QsyState]) -> list[Body]:
    return [a.frame.body for a in step.actions if isinstance(a, SendFrame)]


def one(step: Step[QsyState], kind: type[Action]) -> Action:
    found = [a for a in step.actions if isinstance(a, kind)]
    assert len(found) == 1, step.actions
    return found[0]


def notified(step: Step[QsyState]) -> list[tuple[str, int | None]]:
    return [(a.kind, a.reason) for a in step.actions if isinstance(a, Notify)]


def started(step: Step[QsyState]) -> dict[str, int]:
    return {a.name: a.at_ms for a in step.actions if isinstance(a, StartTimer)}


def finished(step: Step[QsyState]) -> QsyFinished:
    action = one(step, QsyFinished)
    assert isinstance(action, QsyFinished)
    assert step.state.phase is QsyPhase.IDLE
    return action


# ----------------------------------------------------------------- settings


def test_timing_defaults_decisions_0101_and_0102() -> None:
    # 3 repeats, each a 15 s wait after a 2.5 s COMMIT, the last COMMIT and the 2 s
    # margin, to 100 ms (decision 0103)
    assert CFG.delay_ms == 57_000
    assert replace(CFG, commit_airtime_ms=2_550).delay_ms == 57_200
    assert replace(CFG, commit_airtime_ms=2_530).delay_ms == 57_200  # rounded up
    assert CFG.confirmation_window_ms == 64_000
    assert CFG.accepted_wait_ms == 8 * 15_000


def test_delay_meets_spec_12_3_with_the_simulated_airtimes() -> None:
    """T6.5: delay >= retries x (COMMIT + ACK airtime + 2 x turnaround) + margin,
    with this link profile's real airtimes (A.2, A.4); and the COMMIT airtime the
    delay assumes covers a real COMMIT."""

    def on_air(body: QsyCommit | QsyCommitAck) -> int:
        size = len(encode_frame(frame(body, isinstance(body, QsyCommitAck))))
        return PTT_ON_MS + sim_profile.airtime_ms(3 + 2 + size, sim_profile.ROBUST_MODE)

    commit = on_air(QsyCommit(0xFFFF, 2, 0xFFFF, 0xFFFF, 255))
    ack = on_air(QsyCommitAck(0xFFFF, 2))
    turnaround = 300  # A.4: the turnaround guard
    minimum = CFG.commit_retries * (commit + ack + 2 * turnaround) + CFG.retune_margin_ms
    assert CFG.commit_airtime_ms >= commit
    assert CFG.delay_ms >= minimum
    assert CFG.delay_ms // 100 <= 0xFFFF  # it fits the COMMIT's field (spec 12.2)
    assert CFG.confirmation_window_ms // 100 <= 0xFFFF


def test_candidate_checks_reachable_then_permitted() -> None:
    assert check_candidate(CFG, C1, DISCOVERY) is None
    assert check_candidate(CFG, UNREACHABLE, DISCOVERY) is QsyRejectReason.LOCAL_RADIO_LIMITATION
    assert check_candidate(CFG, NOT_PERMITTED, DISCOVERY) is QsyRejectReason.FREQUENCY_NOT_PERMITTED
    # reachability first: unreachable and not permitted gives 3 (decision 0100)
    both = QsyCandidate(14_100_000, 9)
    assert check_candidate(CFG, both, DISCOVERY) is QsyRejectReason.LOCAL_RADIO_LIMITATION
    # the whole passband, both ends included (decision 0100 point 2)
    edge = QsyCandidate(BAND[1] - 2_700, 1)
    assert check_candidate(CFG, edge, DISCOVERY) is None
    assert check_candidate(CFG, replace(edge, dial_hz=edge.dial_hz + 1), DISCOVERY) is not None
    # no declaration, no QSY
    assert check_candidate(replace(CFG, reachable_hz=()), C1, DISCOVERY) is not None


def test_candidate_cross_band_needs_permission() -> None:
    assert check_candidate(CFG, CROSS_BAND, DISCOVERY) is QsyRejectReason.FREQUENCY_NOT_PERMITTED
    assert check_candidate(replace(CFG, cross_band=True), CROSS_BAND, DISCOVERY) is None


def test_responder_choice_first_passing_else_common_reason_else_0() -> None:
    assert choose(CFG, (UNREACHABLE, C1, C2), DISCOVERY) == 1
    assert choose(CFG, (UNREACHABLE, UNREACHABLE), DISCOVERY) is QsyRejectReason(3)
    assert choose(CFG, (NOT_PERMITTED,), DISCOVERY) is QsyRejectReason(1)
    assert choose(CFG, (UNREACHABLE, NOT_PERMITTED), DISCOVERY) is QsyRejectReason(0)


def test_transition_ids_count_from_1_and_skip_0() -> None:
    assert next_transition_id(0) == 1
    assert next_transition_id(1) == 2
    assert next_transition_id(0xFFFF) == 1


# --------------------------------------------------------------- initiator


def quiescing(now: int = 1_000) -> QsyState:
    return INIT.step(QsyState(SID), MoveRequested((C1, C2), True), now).state


def proposed(now: int = 2_000) -> QsyState:
    return INIT.step(quiescing(), Quiesced(1), now).state


def commit_sent(now: int = 5_000) -> QsyState:
    return INIT.step(proposed(), from_resp(QsyAccept(1, 1)), now).state


def commit_body(state: QsyState, tries: int = 1) -> QsyCommit:
    return QsyCommit(1, state.index, CFG.delay_ms // 100, 640, 4 - tries)


def committed(now: int = 6_000) -> QsyState:
    state = commit_sent()
    return INIT.step(state, FrameSent(frame(commit_body(state), False)), now).state


def i_wait(now: int = 7_000) -> QsyState:
    return INIT.step(committed(), from_resp(QsyCommitAck(1, 1)), now).state


def i_retuning() -> QsyState:
    state = i_wait()
    assert state.instant_ms is not None
    return INIT.step(state, fired("instant", 1, state.instant_ms), state.instant_ms).state


def i_rendezvous(now: int = 60_000) -> QsyState:
    return INIT.step(i_retuning(), RetuneDone(1, True), now).state


def test_initiator_connected_move_requested_quiesces() -> None:
    step = INIT.step(QsyState(SID), MoveRequested((C1, C2), True), 1_000)
    assert step.state.phase is QsyPhase.QUIESCING
    assert step.state.transition_id == 1
    assert step.state.candidates == (C1, C2)
    assert one(step, Quiesce) == Quiesce(1)
    assert started(step) == {"qsy-quiesce-1": 1_000 + CFG.quiesce_limit_ms}
    assert sent(step) == []


def test_the_operators_candidates_are_proposed_as_he_named_them() -> None:
    # Decision 0127: his own ranges, band and channel profiles hold for what others
    # propose. A frame carries three candidates.
    named = (UNREACHABLE, NOT_PERMITTED, CROSS_BAND)
    for cfg in (CFG, replace(CFG, reachable_hz=(), authorized=frozenset())):
        init = QsyInitiator(cfg)
        state = init.step(QsyState(SID), MoveRequested((*named, C1), True), 1_000).state
        assert state.candidates == named
        (proposal,) = sent(init.step(state, Quiesced(1), 2_000))
        assert isinstance(proposal, QsyPropose) and proposal.candidates == named


def test_initiator_connected_move_requested_without_a_candidate_stays() -> None:
    step = INIT.step(QsyState(SID), MoveRequested((), True), 1_000)
    assert step.state == QsyState(SID)
    assert notified(step) == [("qsy_no_candidate", None)]


def test_initiator_connected_move_requested_with_another_session_refuses() -> None:
    step = INIT.step(QsyState(SID), MoveRequested((C1,), False), 1_000)
    assert step.state == QsyState(SID)
    assert notified(step) == [("qsy_refused", 3)]


def test_initiator_move_requested_during_a_transaction_is_refused() -> None:
    state = proposed()
    step = INIT.step(state, MoveRequested((C1,), True), 3_000)
    assert step.state == state and notified(step) == [("qsy_busy", None)]


@pytest.mark.parametrize("event", [Quiesced(1), fired("quiesce", 1, 16_000)])
def test_initiator_quiescing_acknowledged_or_limit_proposes(event: Quiesced | TimerFired) -> None:
    step = INIT.step(quiescing(), event, 2_000)
    assert step.state.phase is QsyPhase.PROPOSED
    assert one(step, QsyBegins) == QsyBegins(1)
    assert sent(step) == [QsyPropose(1, 150, (C1, C2))]
    assert CancelTimer("qsy-quiesce-1") in step.actions
    assert started(step) == {}  # the wait starts when the job ends (0102 point 1)


def test_initiator_quiescing_abandoned_sends_nothing() -> None:
    """Decision 0101 point 18: a local disconnect while quiescing ends the transaction."""
    step = INIT.step(quiescing(), Abandon(), 1_500)
    assert step.state.phase is QsyPhase.IDLE
    assert sent(step) == [] and CancelTimer("qsy-quiesce-1") in step.actions
    assert INIT.step(step.state, Quiesced(1), 2_000) == Step(step.state)


@pytest.mark.parametrize("job", [FrameSent, FrameNotSent])
def test_initiator_proposed_wait_starts_when_the_job_ends(
    job: type[FrameSent] | type[FrameNotSent],
) -> None:
    state = proposed()
    step = INIT.step(state, job(frame(QsyPropose(1, 150, (C1, C2)), False)), 4_500)
    assert started(step) == {"qsy-wait-1": 4_500 + CFG.response_wait_ms}


def test_initiator_proposed_accept_sends_commit() -> None:
    step = INIT.step(proposed(), from_resp(QsyAccept(1, 1)), 5_000)
    assert step.state.phase is QsyPhase.COMMIT_SENT and step.state.index == 1
    commit = one(step, SendCommit)
    assert isinstance(commit, SendCommit) and commit.instant_ms is None
    assert commit.frame.body == QsyCommit(1, 1, 570, 640, 3)
    assert CancelTimer("qsy-wait-1") in step.actions


@pytest.mark.parametrize(
    "body",
    [QsyAccept(1, 2), QsyAccept(2, 0)],  # no such candidate; another transaction
)
def test_initiator_proposed_invalid_accept_is_ignored(body: QsyAccept) -> None:
    state = proposed()
    assert INIT.step(state, from_resp(body), 5_000) == Step(state)


def test_initiator_proposed_reject_ends_connected() -> None:
    step = INIT.step(proposed(), from_resp(QsyReject(1, 2)), 5_000)
    assert finished(step) == QsyFinished(1, QsyOutcome.CONNECTED)
    assert ("qsy_rejected", 2) in notified(step)
    assert CancelTimer("qsy-wait-1") in step.actions


def test_initiator_proposed_no_answer_after_retries_ends_connected() -> None:
    state, now, proposes = proposed(), 2_000, 1
    for _ in range(CFG.proposal_retries):
        step = INIT.step(state, fired("wait", 1, now), now)
        assert sent(step) == [QsyPropose(1, 150, (C1, C2))]  # the same ID and candidates
        state, proposes = step.state, proposes + 1
    assert proposes == CFG.proposal_retries + 1
    step = INIT.step(state, fired("wait", 1, now), now)
    assert finished(step) == QsyFinished(1, QsyOutcome.CONNECTED)
    assert ("qsy_no_answer", None) in notified(step) and sent(step) == []


def test_initiator_commit_sent_first_tx_completion_fixes_the_instant() -> None:
    state = commit_sent()
    step = INIT.step(state, FrameSent(frame(commit_body(state), False)), 6_000)
    assert step.state.instant_ms == 6_000 + CFG.delay_ms
    assert started(step) == {
        "qsy-wait-1": 6_000 + CFG.response_wait_ms,
        "qsy-instant-1": 6_000 + CFG.delay_ms,
    }
    # a later COMMIT on the air never moves it
    again = INIT.step(step.state, FrameSent(frame(commit_body(state, 2), False)), 22_000)
    assert again.state.instant_ms == 6_000 + CFG.delay_ms
    assert started(again) == {"qsy-wait-1": 22_000 + CFG.response_wait_ms}


def test_initiator_commit_sent_job_not_sent_fixes_nothing() -> None:
    state = commit_sent()
    step = INIT.step(state, FrameNotSent(frame(commit_body(state), False)), 6_000)
    assert step.state.instant_ms is None
    assert started(step) == {"qsy-wait-1": 6_000 + CFG.response_wait_ms}


def test_initiator_commit_job_of_another_session_is_ignored() -> None:
    state = commit_sent()
    other = frame(commit_body(state), False, sid=SID + 1)
    assert INIT.step(state, FrameSent(other), 6_000) == Step(state)
    assert INIT.step(state, FrameNotSent(other), 6_000) == Step(state)


def test_initiator_commit_sent_ack_with_instant_fixed_waits() -> None:
    step = INIT.step(committed(), from_resp(QsyCommitAck(1, 1)), 7_000)
    assert step.state.phase is QsyPhase.WAIT
    assert CancelTimer("qsy-wait-1") in step.actions and sent(step) == []


def test_initiator_commit_sent_ack_before_tx_completion_is_ignored() -> None:
    state = commit_sent()
    assert INIT.step(state, from_resp(QsyCommitAck(1, 1)), 5_500) == Step(state)


def test_initiator_commit_sent_repeat_carries_the_remaining_delay() -> None:
    state = committed()  # instant 6_000 + 57_000 = 63_000
    step = INIT.step(state, fired("wait", 1, 21_000), 21_050)
    commit = one(step, SendCommit)
    assert isinstance(commit, SendCommit)
    assert commit.instant_ms == 63_000  # the runtime restamps it at TX time
    assert commit.frame.body == QsyCommit(1, 1, 419, 640, 2)
    assert step.state.tries == 2


def test_initiator_commit_sent_tries_exhausted_with_instant_keeps_schedule() -> None:
    state = replace(committed(), tries=CFG.commit_retries + 1)
    step = INIT.step(state, fired("wait", 1, 50_000), 50_000)
    assert step.state.phase is QsyPhase.WAIT and sent(step) == []


def test_initiator_commit_sent_failed_final_job_means_no_move() -> None:
    """0102 point 1: a job that ended without going on the air is not a transmission."""
    state, now = commit_sent(), 5_000
    for tries in range(1, CFG.commit_retries + 2):
        state = INIT.step(state, FrameNotSent(frame(commit_body(state, tries), False)), now).state
        assert state.instant_ms is None
        now += CFG.response_wait_ms
        step = INIT.step(state, fired("wait", 1, now), now)
        state = step.state
    assert finished(step) == QsyFinished(1, QsyOutcome.CONNECTED)
    assert ("qsy_not_committed", None) in notified(step)
    assert not any(isinstance(a, Retune) for a in step.actions)


def test_initiator_commit_sent_only_the_final_job_on_the_air_moves() -> None:
    state, now = commit_sent(), 5_000
    for tries in range(1, CFG.commit_retries + 1):
        state = INIT.step(state, FrameNotSent(frame(commit_body(state, tries), False)), now).state
        now += CFG.response_wait_ms
        state = INIT.step(state, fired("wait", 1, now), now).state
    last = INIT.step(state, FrameSent(frame(commit_body(state, 4), False)), now + 3_000)
    assert last.state.instant_ms == now + 3_000 + CFG.delay_ms
    step = INIT.step(last.state, fired("wait", 1, now + 18_000), now + 18_000)
    assert step.state.phase is QsyPhase.WAIT


def test_initiator_commit_sent_instant_stops_repeats_and_retunes() -> None:
    """0102 point 4."""
    state = committed()
    assert state.instant_ms is not None
    step = INIT.step(state, fired("instant", 1, state.instant_ms), state.instant_ms)
    assert step.state.phase is QsyPhase.RETUNING
    assert one(step, Retune) == Retune(1, C2.dial_hz)
    assert CancelTimer("qsy-wait-1") in step.actions and sent(step) == []


def test_initiator_wait_instant_retunes() -> None:
    state = i_wait()
    assert state.instant_ms is not None
    step = INIT.step(state, fired("instant", 1, state.instant_ms), state.instant_ms)
    assert step.state.phase is QsyPhase.RETUNING
    assert step.actions == (Retune(1, C2.dial_hz),)  # nothing sent before RetuneDone(ok)


def test_initiator_retuning_done_ok_probes_with_the_transition_id() -> None:
    step = INIT.step(i_retuning(), RetuneDone(1, True), 60_000)
    assert step.state.phase is QsyPhase.RENDEZVOUS
    probe = one(step, SendFrame)
    assert isinstance(probe, SendFrame)
    assert probe.frame.body == LinkProbe(1, 1, 0)
    assert isinstance(probe.frame.header, SessionHeader) and probe.frame.header.poll
    assert started(step) == {
        "qsy-window-1": 60_000 + CFG.confirmation_window_ms,
        "qsy-probe-1": 60_000 + CFG.rendezvous_interval_ms,
    }


def test_initiator_retuning_done_failed_returns() -> None:
    step = INIT.step(i_retuning(), RetuneDone(1, False), 60_000)
    assert step.state.phase is QsyPhase.RETURNING
    assert one(step, Retune) == Retune(1, DISCOVERY) and sent(step) == []


def test_initiator_rendezvous_reply_ends_connected_moved() -> None:
    step = INIT.step(i_rendezvous(), from_resp(LinkProbeReply(1, 1, 0, None, 4)), 63_000)
    assert finished(step) == QsyFinished(1, QsyOutcome.CONNECTED, moved=True)
    assert CancelTimer("qsy-window-1") in step.actions


def test_initiator_rendezvous_probes_at_each_interval() -> None:
    step = INIT.step(i_rendezvous(), fired("probe", 1, 75_000), 75_000)
    assert sent(step) == [LinkProbe(2, 1, 0)]
    assert started(step) == {"qsy-probe-1": 75_000 + CFG.rendezvous_interval_ms}


def test_initiator_rendezvous_reply_for_no_transition_is_ignored() -> None:
    state = i_rendezvous()
    assert INIT.step(state, from_resp(LinkProbeReply(1, 0, 0, None, 4)), 63_000) == Step(state)


def test_initiator_rendezvous_window_ends_returns() -> None:
    step = INIT.step(i_rendezvous(), fired("window", 1, 124_000), 124_000)
    assert step.state.phase is QsyPhase.RETURNING
    assert one(step, Retune) == Retune(1, DISCOVERY)
    assert CancelTimer("qsy-probe-1") in step.actions and sent(step) == []


def test_initiator_reply_and_window_at_the_same_instant_both_orders_are_safe() -> None:
    """Decision 0101 point 15."""
    reply, window = from_resp(LinkProbeReply(1, 1, 0, None, 4)), fired("window", 1, 124_000)
    first = INIT.step(i_rendezvous(), reply, 124_000)
    assert finished(first).moved
    assert INIT.step(first.state, window, 124_000) == Step(first.state)
    other = INIT.step(i_rendezvous(), window, 124_000)
    assert other.state.phase is QsyPhase.RETURNING
    assert INIT.step(other.state, reply, 124_000) == Step(other.state)


def test_initiator_returning_done_ok_ends_in_recovery() -> None:
    state = INIT.step(i_rendezvous(), fired("window", 1, 124_000), 124_000).state
    step = INIT.step(state, RetuneDone(1, True), 125_000)
    assert finished(step) == QsyFinished(1, QsyOutcome.RECOVERY)
    assert sent(step) == []  # the session machine sends RESUME (0102 point 5)


def test_initiator_returning_done_failed_ends_stranded() -> None:
    state = INIT.step(i_rendezvous(), fired("window", 1, 124_000), 124_000).state
    step = INIT.step(state, RetuneDone(1, False), 125_000)
    assert finished(step) == QsyFinished(1, QsyOutcome.STRANDED)
    assert ("qsy_stranded", None) in notified(step)


def test_initiator_stale_events_are_ignored() -> None:
    """Decision 0101 point 13."""
    state = i_retuning()
    assert INIT.step(state, RetuneDone(2, True), 60_000) == Step(state)
    assert INIT.step(state, fired("instant", 2, 60_000), 60_000) == Step(state)
    idle = INIT.step(proposed(), from_resp(QsyReject(1, 0)), 5_000).state
    assert INIT.step(idle, from_resp(QsyAccept(1, 0)), 6_000) == Step(idle)  # reopens nothing
    assert INIT.step(idle, from_resp(QsyCommitAck(1, 0)), 6_000) == Step(idle)


def test_initiator_next_transaction_takes_the_next_id() -> None:
    idle = INIT.step(proposed(), from_resp(QsyReject(1, 0)), 5_000).state
    step = INIT.step(idle, MoveRequested((C1,), True), 9_000)
    assert step.state.transition_id == 2 and one(step, Quiesce) == Quiesce(2)


def test_initiator_frames_of_another_session_are_ignored() -> None:
    state = proposed()
    other = FrameReceived(frame(QsyAccept(1, 0), True, sid=SID + 1))
    assert INIT.step(state, other, 5_000) == Step(state)


# --------------------------------------------------------------- responder

PROPOSE = QsyPropose(1, 150, (UNREACHABLE, C1, C2))


def accepted(now: int = 3_000) -> QsyState:
    return RESP.step(QsyState(SID), proposal(PROPOSE), now).state


def waiting(now: int = 4_000) -> QsyState:
    return RESP.step(accepted(), FrameSent(frame(QsyAccept(1, 1), True)), now).state


def r_wait(now: int = 8_000) -> QsyState:
    return RESP.step(waiting(), from_init(QsyCommit(1, 1, 495, 640, 3)), now).state


def r_retuning() -> QsyState:
    state = r_wait()
    assert state.instant_ms is not None
    return RESP.step(state, fired("instant", 1, state.instant_ms), state.instant_ms).state


def r_rendezvous(now: int = 60_000) -> QsyState:
    return RESP.step(r_retuning(), RetuneDone(1, True), now).state


def test_responder_connected_propose_accepts_the_first_passing() -> None:
    step = RESP.step(QsyState(SID), proposal(PROPOSE), 3_000)
    assert step.state.phase is QsyPhase.ACCEPTED
    assert step.state.index == 1 and step.state.transition_id == 1
    assert one(step, QsyBegins) == QsyBegins(1)
    assert sent(step) == [QsyAccept(1, 1)]
    assert started(step) == {}  # the accepted wait starts when the job ends


@pytest.mark.parametrize(
    ("candidates", "sole", "reason"),
    [
        ((UNREACHABLE,), True, 3),
        ((NOT_PERMITTED,), True, 1),
        ((UNREACHABLE, NOT_PERMITTED), True, 0),
        ((CROSS_BAND,), True, 1),
        ((C1,), False, 3),  # another session (point 16)
    ],
)
def test_responder_connected_propose_rejects(
    candidates: tuple[QsyCandidate, ...], sole: bool, reason: int
) -> None:
    step = RESP.step(QsyState(SID), proposal(QsyPropose(1, 150, candidates), sole), 3_000)
    assert step.state.phase is QsyPhase.IDLE
    assert step.state.transition_id == 1  # remembered for duplicates and RESUME
    assert sent(step) == [QsyReject(1, reason)]
    assert not any(isinstance(a, QsyBegins) for a in step.actions)


def test_responder_with_no_reachable_ranges_rejects_with_3() -> None:
    resp = QsyResponder(replace(CFG, reachable_hz=()))
    step = resp.step(QsyState(SID), proposal(QsyPropose(1, 150, (C1, C2))), 3_000)
    assert sent(step) == [QsyReject(1, 3)]


@pytest.mark.parametrize("job", [FrameSent, FrameNotSent])
def test_responder_accepted_wait_starts_when_the_first_accept_job_ends(
    job: type[FrameSent] | type[FrameNotSent],
) -> None:
    """0102 point 2: an ACCEPT that never went out still starts the wait."""
    step = RESP.step(accepted(), job(frame(QsyAccept(1, 1), True)), 4_000)
    assert started(step) == {"qsy-accepted-1": 4_000 + CFG.accepted_wait_ms}
    later = RESP.step(step.state, FrameSent(frame(QsyAccept(1, 1), True)), 20_000)
    assert later == Step(step.state)  # a later ACCEPT does not restart it


def test_responder_accepted_commit_fixes_the_instant_and_acks() -> None:
    step = RESP.step(waiting(), from_init(QsyCommit(1, 1, 495, 640, 3)), 8_000)
    assert step.state.phase is QsyPhase.WAIT
    assert step.state.instant_ms == 8_000 + 49_500
    assert step.state.window_ms == 64_000
    assert sent(step) == [QsyCommitAck(1, 1)]
    assert CancelTimer("qsy-accepted-1") in step.actions
    assert started(step) == {"qsy-instant-1": 57_500}


def test_responder_accepted_commit_for_another_candidate_is_ignored() -> None:
    state = waiting()
    assert RESP.step(state, from_init(QsyCommit(1, 0, 495, 640, 3)), 8_000) == Step(state)


def test_responder_accepted_wait_ends_connected_and_keeps_the_id() -> None:
    step = RESP.step(waiting(), fired("accepted", 1, 124_000), 124_000)
    assert finished(step) == QsyFinished(1, QsyOutcome.CONNECTED)
    assert ("qsy_no_commit", None) in notified(step)
    assert step.state.transition_id == 1
    late = RESP.step(step.state, from_init(QsyCommit(1, 1, 10, 640, 0)), 125_000)
    assert late == Step(step.state)  # a COMMIT after the wait is ignored


def test_responder_wait_repeated_commit_acks_and_never_moves_the_instant() -> None:
    state = r_wait()  # instant 57_500
    within = RESP.step(state, from_init(QsyCommit(1, 1, 335, 640, 2)), 24_000)
    assert within.state == state and sent(within) == [QsyCommitAck(1, 1)]
    assert notified(within) == []
    off = RESP.step(state, from_init(QsyCommit(1, 1, 300, 640, 2)), 24_000)  # 3.5 s early
    assert off.state == state and sent(off) == [QsyCommitAck(1, 1)]
    assert notified(off) == [("qsy_timing_mismatch", None)]
    dup = RESP.step(state, DuplicateReceived(frame(QsyCommit(1, 1, 495, 640, 3), False)), 8_500)
    assert dup.state == state and sent(dup) == [QsyCommitAck(1, 1)]


def test_responder_wait_instant_retunes() -> None:
    state = r_wait()
    assert state.instant_ms is not None
    step = RESP.step(state, fired("instant", 1, state.instant_ms), state.instant_ms)
    assert step.state.phase is QsyPhase.RETUNING
    assert step.actions == (Retune(1, C1.dial_hz),)


def test_responder_retuning_done_ok_listens() -> None:
    step = RESP.step(r_retuning(), RetuneDone(1, True), 60_000)
    assert step.state.phase is QsyPhase.RENDEZVOUS and sent(step) == []
    assert started(step) == {"qsy-window-1": 60_000 + 64_000}


def test_responder_retuning_done_failed_returns() -> None:
    step = RESP.step(r_retuning(), RetuneDone(1, False), 60_000)
    assert step.state.phase is QsyPhase.RETURNING
    assert one(step, Retune) == Retune(1, DISCOVERY)


def test_responder_rendezvous_probe_is_answered() -> None:
    step = RESP.step(r_rendezvous(), from_init(LinkProbe(7, 1, 0)), 61_000)
    assert step.state.replied and step.state.phase is QsyPhase.RENDEZVOUS
    assert sent(step) == [LinkProbeReply(7, 1, 0, None, 4)]
    dup = RESP.step(step.state, DuplicateReceived(frame(LinkProbe(7, 1, 0), False)), 61_500)
    assert sent(dup) == [LinkProbeReply(7, 1, 0, None, 4)]


def test_responder_rendezvous_next_initiator_frame_after_a_reply_ends_connected() -> None:
    state = RESP.step(r_rendezvous(), from_init(LinkProbe(7, 1, 0)), 61_000).state
    poll = from_init(LinkProbe(1, 0, 0))
    step = RESP.step(state, poll, 64_000)
    assert finished(step) == QsyFinished(1, QsyOutcome.CONNECTED, moved=True, frame=poll.frame)
    assert CancelTimer("qsy-window-1") in step.actions


def test_responder_rendezvous_other_frame_before_a_reply_is_ignored() -> None:
    state = r_rendezvous()
    assert RESP.step(state, from_init(LinkProbe(1, 0, 0)), 61_000) == Step(state)


def test_responder_rendezvous_window_ends_returns() -> None:
    step = RESP.step(r_rendezvous(), fired("window", 1, 124_000), 124_000)
    assert step.state.phase is QsyPhase.RETURNING
    assert one(step, Retune) == Retune(1, DISCOVERY) and sent(step) == []


def test_responder_returning_done_ok_ends_in_passive_recovery() -> None:
    state = RESP.step(r_rendezvous(), fired("window", 1, 124_000), 124_000).state
    step = RESP.step(state, RetuneDone(1, True), 125_000)
    assert finished(step) == QsyFinished(1, QsyOutcome.RECOVERY) and sent(step) == []


def test_responder_returning_done_failed_ends_stranded() -> None:
    state = RESP.step(r_rendezvous(), fired("window", 1, 124_000), 124_000).state
    step = RESP.step(state, RetuneDone(1, False), 125_000)
    assert finished(step) == QsyFinished(1, QsyOutcome.STRANDED)
    assert ("qsy_stranded", None) in notified(step)


# ------------------------------------------------- duplicates (spec 12.4)


@pytest.mark.parametrize("as_duplicate", [False, True])
def test_responder_same_id_and_candidates_gets_the_cached_answer(as_duplicate: bool) -> None:
    state = waiting()
    event = DuplicateReceived(frame(PROPOSE, False)) if as_duplicate else proposal(PROPOSE)
    step = RESP.step(state, event, 9_000)
    assert step.state == state and sent(step) == [QsyAccept(1, 1)]
    assert started(step) == {}  # nothing restarts


def test_responder_cached_reject_is_sent_again() -> None:
    body = QsyPropose(1, 150, (UNREACHABLE,))
    state = RESP.step(QsyState(SID), proposal(body), 3_000).state
    step = RESP.step(state, proposal(body), 18_000)
    assert step.state == state and sent(step) == [QsyReject(1, 3)]


def test_responder_same_id_other_candidates_rejects_5() -> None:
    state = waiting()
    step = RESP.step(state, proposal(QsyPropose(1, 150, (C2,))), 9_000)
    assert step.state == state and sent(step) == [QsyReject(1, 5)]


def test_responder_older_id_is_discarded() -> None:
    state = RESP.step(QsyState(SID), proposal(replace(PROPOSE, transition_id=5)), 3_000).state
    assert RESP.step(state, proposal(replace(PROPOSE, transition_id=4)), 9_000) == Step(state)


def test_responder_new_id_while_active_rejects_6() -> None:
    for state in (accepted(), waiting(), r_wait(), r_retuning(), r_rendezvous()):
        step = RESP.step(state, proposal(replace(PROPOSE, transition_id=2)), 61_000)
        assert step.state == state and sent(step) == [QsyReject(2, 6)]


def test_responder_new_id_after_a_transaction_is_evaluated_across_the_wrap() -> None:
    old = replace(PROPOSE, transition_id=0xFFFF)
    idle = RESP.step(QsyState(SID), proposal(replace(old, candidates=(UNREACHABLE,))), 3_000).state
    assert idle.phase is QsyPhase.IDLE and idle.transition_id == 0xFFFF
    step = RESP.step(idle, proposal(replace(PROPOSE, transition_id=1)), 9_000)
    assert step.state.transition_id == 1 and sent(step) == [QsyAccept(1, 1)]


def test_responder_duplicate_of_a_proposal_never_evaluated_is_ignored() -> None:
    state = waiting()
    other = DuplicateReceived(frame(replace(PROPOSE, transition_id=2), False))
    idle = replace(state, phase=QsyPhase.IDLE)
    assert RESP.step(idle, other, 9_000) == Step(idle)


def test_responder_abandon_cancels_the_transaction() -> None:
    step = RESP.step(r_wait(), Abandon(), 9_000)
    assert step.state.phase is QsyPhase.IDLE
    assert CancelTimer("qsy-instant-1") in step.actions and sent(step) == []


def test_events_for_nothing_in_progress_change_nothing() -> None:
    """Stale or unrelated events leave each state alone (decision 0101 point 13)."""
    cases = [
        (INIT, quiescing(), Quiesced(2)),
        (INIT, proposed(), FrameSent(frame(QsyAccept(1, 0), True))),
        (INIT, proposed(), FrameSent(frame(QsyPropose(2, 150, (C1,)), False))),
        (INIT, i_wait(), from_resp(QsyCommitAck(1, 1))),
        (INIT, i_rendezvous(), RetuneDone(1, True)),
        (RESP, r_wait(), fired("accepted", 1, 9_000)),
        (RESP, r_retuning(), RetuneDone(2, True)),
        (RESP, r_rendezvous(), from_resp(LinkProbeReply(1, 1, 0, None, 4))),
        (RESP, waiting(), Proposed(frame(QsyPropose(2, 150, (C1,)), False, sid=SID + 1), 0, True)),
        (RESP, QsyState(SID), from_init(QsyCommit(1, 0, 10, 640, 0))),
    ]
    for machine, state, event in cases:
        assert machine.step(state, event, 9_000) == Step(state), event


# ------------------------------------------------- the operator is asked (0170)

ASKS = QsyResponder(replace(CFG, asks=True))
STAY = QsyRejectReason.OPERATOR_DECLINED


def asking(now: int = 3_000, **more: bool) -> QsyState:
    event = replace(proposal(QsyPropose(1, 150, (UNREACHABLE, C1))), **{"by_itself": False, **more})
    return ASKS.step(QsyState(SID), event, now).state


def repeated(now: int, state: QsyState) -> Step[QsyState]:
    return ASKS.step(state, proposal(QsyPropose(1, 150, (UNREACHABLE, C1))), now)


@pytest.mark.parametrize(
    ("candidates", "by_itself", "asks"),
    [((C1,), False, True), ((UNREACHABLE,), True, True), ((C1,), True, False)],
)
def test_what_the_station_does_not_do_by_itself_is_asked(
    candidates: tuple[QsyCandidate, ...], by_itself: bool, asks: bool
) -> None:
    event = replace(proposal(QsyPropose(1, 150, candidates)), by_itself=by_itself)
    step = ASKS.step(QsyState(SID), event, 3_000)
    if not asks:
        assert sent(step) == [QsyAccept(1, 0)]
        return
    assert step.state.phase is QsyPhase.ASKING and sent(step) == []
    assert one(step, QsyBegins) == QsyBegins(1)  # the session's records wait
    assert notified(step) == [("qsy_asked", None)]
    assert started(step) == {"qsy-ask-1": 3_000 + ASKS.cfg.ask_wait_ms}


def test_a_station_with_another_session_does_not_ask() -> None:
    step = ASKS.step(QsyState(SID), proposal(PROPOSE, sole=False), 3_000)
    assert sent(step) == [QsyReject(1, 3)] and step.state.phase is QsyPhase.IDLE


def test_a_station_that_cannot_ask_declines_what_it_does_not_do_by_itself() -> None:
    event = replace(proposal(PROPOSE), by_itself=False)
    assert sent(RESP.step(QsyState(SID), event, 3_000)) == [QsyReject(1, STAY)]


def test_the_operator_goes_where_the_station_would_not() -> None:
    step = ASKS.step(asking(), Decided(0), 5_000)
    assert step.state.phase is QsyPhase.ACCEPTED and step.state.index == 0
    assert sent(step) == [QsyAccept(1, 0)] and CancelTimer("qsy-ask-1") in step.actions
    assert ASKS.step(asking(), Decided(2), 5_000).state == asking()  # there is no such one


def test_the_operator_stays() -> None:
    step = ASKS.step(asking(), Decided(None), 5_000)
    assert sent(step) == [QsyReject(1, STAY)]
    assert finished(step) == QsyFinished(1, QsyOutcome.CONNECTED)
    assert sent(repeated(20_000, step.state)) == [QsyReject(1, STAY)]  # it was not heard


@pytest.mark.parametrize(("index", "answer"), [(1, QsyAccept(1, 1)), (None, QsyReject(1, STAY))])
def test_a_late_answer_waits_for_the_next_proposal(
    index: int | None, answer: QsyAccept | QsyReject
) -> None:
    late = 3_000 + ASKS.cfg.answer_window_ms + 1  # it would meet the next PROPOSE
    step = ASKS.step(asking(), Decided(index), late)
    assert step.state.phase is QsyPhase.ASKING and step.actions == ()
    assert ASKS.step(step.state, Decided(0), late + 1) == Step(step.state)  # answered once
    after = repeated(20_000, step.state)
    assert sent(after) == [answer]
    assert after.state.phase is (QsyPhase.IDLE if index is None else QsyPhase.ACCEPTED)


def test_a_repeated_proposal_asks_on() -> None:
    again = repeated(20_000, asking())
    assert sent(again) == [] and notified(again) == []
    assert started(again) == {"qsy-ask-1": 20_000 + ASKS.cfg.ask_wait_ms}
    dup = ASKS.step(
        again.state, DuplicateReceived(frame(QsyPropose(1, 150, (UNREACHABLE, C1)), False)), 37_000
    )
    assert started(dup) == {"qsy-ask-1": 37_000 + ASKS.cfg.ask_wait_ms}


@pytest.mark.parametrize(("answered", "told"), [(False, "qsy_unanswered"), (True, "qsy_too_late")])
@pytest.mark.parametrize("ends", ["wait", "frame"])
def test_an_initiator_that_gave_up_is_not_answered(answered: bool, told: str, ends: str) -> None:
    state = asking()
    if answered:
        state = ASKS.step(state, Decided(1), 16_000).state
    on = Frame(SessionHeader(FrameType.LINK_PROBE, SID, 0, False, True), LinkProbe(7, 0, 0))
    event = fired("ask", 1, 33_000) if ends == "wait" else FrameReceived(on)
    step = ASKS.step(state, event, 33_000)
    assert sent(step) == [] and notified(step) == [(told, None)]
    assert finished(step) == QsyFinished(
        1, QsyOutcome.CONNECTED, frame=None if ends == "wait" else on
    )
    # A copy that comes still later finds nobody who would go.
    assert sent(repeated(40_000, step.state)) == [QsyReject(1, STAY)]


def test_a_newer_proposal_takes_the_place_of_one_that_was_given_up() -> None:
    newer = proposal(QsyPropose(2, 150, (C1,)))
    step = ASKS.step(asking(), newer, 20_000)
    assert finished(step).frame == newer.frame  # the session hands it over afresh
    assert sent(step) == []


def test_the_last_answer_that_goes_out_arrives_while_the_initiator_listens() -> None:
    cfg = ASKS.cfg
    assert cfg.answer_window_ms + cfg.commit_airtime_ms < cfg.response_wait_ms
    # Between two PROPOSE lie a response wait and a burst, and the ask wait holds them.
    assert cfg.response_wait_ms + 2 * cfg.commit_airtime_ms < cfg.ask_wait_ms
