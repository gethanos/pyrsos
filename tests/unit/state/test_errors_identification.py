# SPDX-License-Identifier: AGPL-3.0-or-later
"""ERROR frames and CALLSIGN_ID scheduling: spec 8.4, 8.6 (T3.5)."""

from pyrsos.codec import CallsignId, Error, Frame, LinkProbe, SessionHeader
from pyrsos.codec.registry import ErrorCode, FrameType
from pyrsos.state import (
    CallsignSent,
    CancelTimer,
    ErrorReporter,
    ErrorState,
    FrameReceived,
    Identification,
    IdentificationConfig,
    IdentificationState,
    LinkLost,
    Notify,
    Offence,
    SendFrame,
    SessionDown,
    SessionUp,
    StartTimer,
    Step,
    TimerFired,
)

SID = 0x3A7C51E2
REPORTER = ErrorReporter(SID, responder=True)


def offending(ftype: FrameType, seq: int, sid: int = SID) -> SessionHeader:
    return SessionHeader(ftype, sid, seq, False, False)


def test_error_names_the_offending_frame_and_uses_this_stations_dir() -> None:
    step = REPORTER.step(
        ErrorState(), Offence(offending(FrameType.RECORD_SINGLE, 17), ErrorCode.INVALID_CHANNEL), 0
    )
    (send,) = step.actions
    assert isinstance(send, SendFrame)
    assert send.frame == Frame(
        SessionHeader(FrameType.ERROR, SID, 0, True, False), Error(3, 0x30, 17)
    )
    assert step.state.reported == (17,)


def test_at_most_one_error_per_offending_sequence_number() -> None:
    state = REPORTER.step(ErrorState(), Offence(offending(FrameType.RECORD_SINGLE, 17), 3), 0).state
    assert (
        REPORTER.step(state, Offence(offending(FrameType.RECORD_FRAGMENT, 17), 5), 1).actions == ()
    )
    assert (
        len(REPORTER.step(state, Offence(offending(FrameType.RECORD_SINGLE, 18), 3), 2).actions)
        == 1
    )


def test_memory_of_answered_sequences_is_bounded() -> None:
    small, state = ErrorReporter(SID, False, remembered=3), ErrorState()
    for seq in range(5):
        state = small.step(state, Offence(offending(FrameType.RECORD_SINGLE, seq), 3), seq).state
    assert state.reported == (2, 3, 4)


def test_no_error_for_another_session() -> None:
    assert (
        REPORTER.step(
            ErrorState(), Offence(offending(FrameType.RECORD_SINGLE, 1, sid=1), 3), 0
        ).actions
        == ()
    )


def test_a_received_error_is_reported_and_changes_nothing() -> None:
    error = FrameReceived(
        Frame(SessionHeader(FrameType.ERROR, SID, 4, False, False), Error(5, 0x31, 9))
    )
    assert REPORTER.step(ErrorState(), error, 0) == Step(ErrorState(), (Notify("peer_error", 5),))
    probe = FrameReceived(
        Frame(SessionHeader(FrameType.LINK_PROBE, SID, 4, False, True), LinkProbe(1, 0, 0))
    )
    assert REPORTER.step(ErrorState(), probe, 0).actions == ()
    assert REPORTER.step(ErrorState(), LinkLost(), 0).actions == ()


# ------------------------------------------------------------ identification

IDENT = Identification(IdentificationConfig("SV1TEU", interval_ms=600_000))


def up() -> IdentificationState:
    return IDENT.step(IdentificationState(), SessionUp(SID, responder=False), 1_000).state


def callsign_frame(responder: bool = False) -> SendFrame:
    return SendFrame(
        Frame(SessionHeader(FrameType.CALLSIGN_ID, SID, 0, responder, False), CallsignId("SV1TEU"))
    )


def test_identification_interval_starts_with_the_session() -> None:
    step = IDENT.step(IdentificationState(), SessionUp(SID, responder=True), 1_000)
    assert step.actions == (StartTimer("callsign_id", 601_000),)
    assert step.state == IdentificationState(SID, True)


def test_callsign_id_when_the_callsign_was_not_sent_for_the_interval() -> None:
    step = IDENT.step(up(), TimerFired("callsign_id", 601_000), 601_000)
    assert step.actions == (callsign_frame(), StartTimer("callsign_id", 1_201_000))


def test_any_frame_carrying_the_callsign_restarts_the_interval() -> None:
    assert IDENT.step(up(), CallsignSent(), 300_000).actions == (
        StartTimer("callsign_id", 900_000),
    )


def test_identification_at_session_end_even_if_the_link_died() -> None:
    step = IDENT.step(up(), SessionDown(), 50_000)
    assert step.actions == (CancelTimer("callsign_id"), callsign_frame())
    assert step.state == IdentificationState()
    quiet = Identification(IdentificationConfig("SV1TEU", at_session_end=False))
    state = quiet.step(IdentificationState(), SessionUp(SID, False), 0).state
    assert quiet.step(state, SessionDown(), 1).actions == (CancelTimer("callsign_id"),)


def test_nothing_outside_a_session() -> None:
    for event in (CallsignSent(), TimerFired("callsign_id", 1), SessionDown()):
        assert IDENT.step(IdentificationState(), event, 1) == Step(IdentificationState())
    assert IDENT.step(up(), TimerFired("other", 5), 5) == Step(up())
