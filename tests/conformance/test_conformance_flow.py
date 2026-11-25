# SPDX-License-Identifier: AGPL-3.0-or-later
"""Credit flow control: spec 7.7, 14.4 F01 and F02 (T4.5)."""

import pytest

from pyrsos.codec import Frame, SessionHeader
from pyrsos.codec.frames import LinkProbeReply, RecordAck, RecordSingle
from pyrsos.codec.registry import FrameType
from pyrsos.state import (
    Acknowledge,
    ChannelUp,
    FrameReceived,
    PollPeer,
    ReceiverConfig,
    ReceiverState,
    RecordReceiver,
    RecordSender,
    SenderConfig,
    SendFrame,
    SendRecord,
    StartTimer,
    TimerFired,
)

SID = 0x3A7C51E2


def credit_reply(credit: int, seq: int) -> FrameReceived:
    header = SessionHeader(FrameType.LINK_PROBE_REPLY, SID, seq, True, False)
    return FrameReceived(Frame(header, LinkProbeReply(seq, 0, 0, None, credit)))


@pytest.mark.conformance("F01")
def test_F01_credit_zero_stops_new_data_probes_and_resumes() -> None:
    tx = RecordSender(SenderConfig(SID, False, 256, 4096, 0))  # the peer is busy
    step = tx.step(tx.initial(), SendRecord(1, b"after the pause"), 0)
    assert not any(isinstance(a, SendFrame) for a in step.actions)  # no new data
    state, now, polls = step.state, 0, 0
    for timer in [a for a in step.actions if isinstance(a, StartTimer)] * 3:
        now = timer.at_ms if now == 0 else now + 10_000
        due = tx.step(state, TimerFired("credit", now), now)
        polls += sum(isinstance(a, PollPeer) for a in due.actions)  # probes at backoff
        assert not any(isinstance(a, SendFrame) for a in due.actions)
        state = due.state
    assert polls == 3
    still = tx.step(state, credit_reply(0, 1), now + 1)  # still busy
    assert not any(isinstance(a, SendFrame) for a in still.actions)
    reopened = tx.step(still.state, credit_reply(4, 2), now + 2)
    sent = [a.frame.body for a in reopened.actions if isinstance(a, SendFrame)]
    assert sent == [RecordSingle(1, 0, b"after the pause")]  # resumes on credit


@pytest.mark.conformance("F02")
def test_F02_the_excess_beyond_credit_is_not_acknowledged() -> None:
    rx = RecordReceiver(ReceiverConfig(SID, True, 4096, initial_credit=2))
    state = rx.step(ReceiverState(), ChannelUp(1), 0).state
    acks = []
    for rid in range(4):  # the sender ignores its credit of 2
        header = SessionHeader(FrameType.RECORD_SINGLE, SID, rid, False, rid == 3)
        step = rx.step(state, FrameReceived(Frame(header, RecordSingle(1, rid, b"x"))), 0)
        state = step.state
        acks += [f.body for a in step.actions if isinstance(a, Acknowledge) for f in a.frames]
    (ack,) = acks  # the POLL on the last frame is answered
    assert isinstance(ack, RecordAck)
    assert {e.record_id for e in ack.entries} == {0, 1}  # records 2 and 3 are not
    assert state.status(1, 2) is None and state.status(1, 3) is None
