# SPDX-License-Identifier: AGPL-3.0-or-later
"""Channel conformance: spec 14.4 H01 and H02 (T3.3)."""

import pytest

from pyrsos.codec import ChannelOpenReply, Frame, ProfileRef
from pyrsos.state import (
    AppSupport,
    ChannelClosed,
    ChannelConfig,
    ChannelGone,
    ChannelPhase,
    Channels,
    ChannelsState,
    CloseChannel,
    FrameReceived,
    OpenChannel,
    Outcome,
    RecordDone,
    RecordSender,
    SenderConfig,
    SendFrame,
    SendRecord,
    SessionEnding,
    Step,
)

SID = 0x3A7C51E2
IM = AppSupport(ProfileRef(0x0001, 1))
INIT = Channels(ChannelConfig(False, SID, (IM,)))
RESP = Channels(ChannelConfig(True, SID, (IM,)))


def frames(step: Step[ChannelsState]) -> list[Frame]:
    return [a.frame for a in step.actions if isinstance(a, SendFrame)]


def deliver(machine: Channels, state: ChannelsState, sent: list[Frame]) -> Step[ChannelsState]:
    """Every frame the other station sent, in order; actions are collected."""
    actions: list[object] = []
    for frame in sent:
        step = machine.step(state, FrameReceived(frame), 0)
        state, actions = step.state, [*actions, *step.actions]
    return Step(state, tuple(actions))  # type: ignore[arg-type]


@pytest.mark.conformance("H01")
def test_H01_both_stations_open_channels_at_once_without_collision() -> None:
    # Spec 7.1: split number ranges, so simultaneous opens never collide.
    a = INIT.step(ChannelsState(), OpenChannel(IM.app), 0)
    b = RESP.step(ChannelsState(), OpenChannel(IM.app), 0)
    a2 = deliver(INIT, a.state, frames(b))  # each receives the other's OPEN
    b2 = deliver(RESP, b.state, frames(a))
    replies = [f.body for f in frames(a2) + frames(b2)]
    assert replies == [ChannelOpenReply(128, 0, ()), ChannelOpenReply(1, 0, ())]  # no status 5
    a3 = deliver(INIT, a2.state, frames(b2))  # and each receives its reply
    b3 = deliver(RESP, b2.state, frames(a2))
    for state in (a3.state, b3.state):
        assert state.open_numbers() == [1, 128]
    assert a3.state.get(1).ours and b3.state.get(128).ours  # type: ignore[union-attr]


@pytest.mark.conformance("H02")
def test_H02_closing_a_channel_with_records_in_flight_ends_them() -> None:
    # Spec 7.1: records in flight on a closing channel end REJECTED 0x03. The
    # channel machine reports every way a channel can close with
    # ChannelClosed, on which the record machines end those records (T4).
    opening = INIT.step(ChannelsState(), OpenChannel(IM.app), 0)
    b = deliver(RESP, ChannelsState(), frames(opening))
    a = deliver(INIT, opening.state, frames(b))
    assert a.state.get(1).phase is ChannelPhase.OPEN  # type: ignore[union-attr]

    local = INIT.step(a.state, CloseChannel(1), 0)
    assert ChannelClosed(1) in local.actions  # closed by this station
    by_peer = deliver(RESP, b.state, frames(local))
    assert ChannelClosed(1) in by_peer.actions  # closed by the peer
    assert by_peer.state.get(1).phase is ChannelPhase.CLOSED  # type: ignore[union-attr]
    ending = INIT.step(a.state, SessionEnding(), 0)
    assert ending.actions[-1] == ChannelClosed(1)  # the session ending
    # The sender's records on the channel end (spec 7.1, revision 12; decision
    # 0072): REJECTED 0x03 when nothing of the record was handed out, delivery
    # unknown when a part is handed out and its outcome is not known: it may be
    # with the modem, and the receiver may already have accepted it.
    tx = RecordSender(SenderConfig(SID, False, 256, 4096, 64))
    in_flight = tx.step(tx.initial(), SendRecord(1, b"in flight"), 0).state
    gone = tx.step(in_flight, ChannelGone(1), 1)
    assert [a for a in gone.actions if isinstance(a, RecordDone)] == [
        RecordDone(1, 0, Outcome.DELIVERY_UNKNOWN)
    ]
    starved = RecordSender(SenderConfig(SID, False, 256, 4096, 0))  # no credit yet
    waiting = starved.step(starved.initial(), SendRecord(1, b"waiting"), 0).state
    gone = starved.step(waiting, ChannelGone(1), 1)
    assert [a for a in gone.actions if isinstance(a, RecordDone)] == [
        RecordDone(1, 0, Outcome.REJECTED, 0x03)
    ]
    answered = deliver(INIT, local.state, frames(by_peer))
    assert answered.state.get(1).phase is ChannelPhase.CLOSED  # type: ignore[union-attr]
