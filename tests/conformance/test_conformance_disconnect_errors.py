# SPDX-License-Identifier: AGPL-3.0-or-later
"""DISCONNECT and ERROR: spec 8.5, 8.6, 14.4 L06 and L07 (T3.5)."""

import pytest

from pyrsos.codec import Disconnect, DisconnectAck, Error, Frame, SessionHeader
from pyrsos.codec.registry import ErrorCode, FrameType
from pyrsos.state import (
    ErrorReporter,
    ErrorState,
    FrameReceived,
    LocalDisconnect,
    Offence,
    Phase,
    SendFrame,
)
from tests.session_pair import A, B, Pair


def sent_by(pair: Pair, station: str, body_type: type) -> list[object]:
    return [f.body for _, s, f, _ in pair.frames if s == station and isinstance(f.body, body_type)]


@pytest.mark.conformance("L06")
def test_L06_duplicate_disconnect_is_acknowledged_again_and_a_wrong_callsign_ignored() -> None:
    pair = Pair(seed=6)
    sid = pair.connect()
    # A DISCONNECT naming a station other than the peer is ignored (spec 8.5).
    forged = Frame(SessionHeader(FrameType.DISCONNECT, sid, 9, False, False), Disconnect(1, "QK1A"))
    pair.feed(B, FrameReceived(forged))
    assert pair.phase(B) is Phase.CONNECTED and sent_by(pair, B, DisconnectAck) == []
    # A disconnects; its first ACK is lost, so it resends DISCONNECT.
    pair.cut(B, pair.now, pair.now + 3_000)
    pair.feed(A, LocalDisconnect())
    pair.run_for(20_000)
    disconnects = sent_by(pair, A, Disconnect)
    acks = sent_by(pair, B, DisconnectAck)
    assert disconnects[0] == Disconnect(1, A) and len(disconnects) == 2
    assert acks == [DisconnectAck(1), DisconnectAck(1)]  # the duplicate is acknowledged again
    assert pair.phase(A) is pair.phase(B) is Phase.CLOSED


@pytest.mark.conformance("L07")
def test_L07_no_error_in_reply_to_an_error() -> None:
    sid = 0x3A7C51E2
    reporter = ErrorReporter(sid, responder=True)
    # Even a malformed ERROR frame, the one case where an ERROR might seem due,
    # is never answered with an ERROR (spec 8.6).
    bad_error = SessionHeader(FrameType.ERROR, sid, 12, False, False)
    assert (
        reporter.step(ErrorState(), Offence(bad_error, ErrorCode.MALFORMED_FRAME), 0).actions == ()
    )
    # A well-formed ERROR is reported to the operator and answered with nothing.
    received = FrameReceived(Frame(bad_error, Error(ErrorCode.INVALID_CHANNEL, 0x30, 5)))
    step = reporter.step(ErrorState(), received, 0)
    assert not any(isinstance(a, SendFrame) for a in step.actions)
