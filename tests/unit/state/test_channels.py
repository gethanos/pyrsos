# SPDX-License-Identifier: AGPL-3.0-or-later
"""Channels: open, reply, close, number ranges and parameter TLVs (spec 7.1, 5.7; T3.3)."""

from dataclasses import replace
from types import MappingProxyType

from pyrsos.codec import (
    ChannelClose,
    ChannelOpen,
    ChannelOpenReply,
    Frame,
    ProfileRef,
    SessionHeader,
)
from pyrsos.codec.frames import ChannelRequest, ChannelResult
from pyrsos.codec.registry import FrameType
from pyrsos.codec.tlv import Tlv
from pyrsos.state import (
    AppSupport,
    CancelTimer,
    Channel,
    ChannelClosed,
    ChannelConfig,
    ChannelPhase,
    Channels,
    ChannelsState,
    CloseChannel,
    FrameReceived,
    LinkLost,
    Notify,
    OpenChannel,
    SendFrame,
    SessionEnding,
    SetupChannels,
    StartBackoff,
    Step,
    TimerFired,
    WithdrawControl,
)

SID = 0x3A7C51E2
IM = ProfileRef(0x0001, 1)
IM2 = ProfileRef(0x0001, 2)
TEL = ProfileRef(0x0100, 1)
MAX_TEXT = Tlv(0x10, b"\x10\x00")
IM_SUPPORT = AppSupport(IM, (MAX_TEXT,), frozenset({0x10}))
INIT = Channels(ChannelConfig(False, SID, (IM_SUPPORT,)))
RESP = Channels(ChannelConfig(True, SID, (IM_SUPPORT,)))


def from_peer(body: object, me_responder: bool, sid: int = SID) -> FrameReceived:
    """A frame from the other role of this session."""
    return FrameReceived(
        Frame(SessionHeader(FrameType.CHANNEL_OPEN, sid, 1, not me_responder, False), body)
    )  # type: ignore[arg-type]


def sent(step: Step[ChannelsState]) -> list[object]:
    return [a.frame.body for a in step.actions if isinstance(a, SendFrame)]


def run(machine: Channels, state: ChannelsState, *events: object) -> Step[ChannelsState]:
    step = Step(state)
    for event in events:
        step = machine.step(step.state, event, 0)  # type: ignore[arg-type]
    return step


# -------------------------------------------------------------------- setup


def test_setup_channels_are_numbered_from_one_in_request_order() -> None:
    requests = (ChannelRequest(IM, (MAX_TEXT,)), ChannelRequest(TEL, ()), ChannelRequest(IM, ()))
    results = (
        ChannelResult(0, (Tlv(0x10, b"\x04\x00"),)),
        ChannelResult(1, ()),
        ChannelResult(0, ()),
    )
    step = INIT.step(ChannelsState(), SetupChannels(requests, results), 0)
    assert step.state.open_numbers() == [1, 3]  # channel 2 was refused
    one = step.state.get(1)
    assert one is not None and one.ours and one.peer_params == (Tlv(0x10, b"\x04\x00"),)
    assert step.actions == (Notify("channel_open", 1), Notify("channel_open", 3))
    resp = RESP.step(ChannelsState(), SetupChannels(requests, results), 0).state
    assert resp.open_numbers() == [1, 3] and resp.get(1).ours is False  # type: ignore[union-attr]


def test_setup_result_with_a_critical_parameter_not_understood_is_closed() -> None:
    # Spec 5.7: the opener closes the channel with reason 1.
    step = INIT.step(
        ChannelsState(),
        SetupChannels((ChannelRequest(IM, ()),), (ChannelResult(0, (Tlv(0x95, b""),)),)),
        0,
    )
    assert step.state.get(1).phase is ChannelPhase.CLOSING  # type: ignore[union-attr]
    assert sent(step) == [ChannelClose(1, 1)]


# --------------------------------------------------------------------- open


def test_each_station_opens_in_its_own_range() -> None:
    init = INIT.step(ChannelsState(), OpenChannel(IM), 0)
    resp = RESP.step(ChannelsState(), OpenChannel(IM), 0)
    assert (
        sent(init) == [ChannelOpen(1, IM, (MAX_TEXT,))]
        and StartBackoff("open:1", 15_000, 0) in init.actions
    )
    assert sent(resp) == [ChannelOpen(128, IM, (MAX_TEXT,))]
    taken = run(
        INIT,
        ChannelsState(),
        SetupChannels((ChannelRequest(IM, ()),), (ChannelResult(0, ()),)),
        OpenChannel(IM),
    )
    assert sent(taken) == [ChannelOpen(2, IM, (MAX_TEXT,))]  # 1 is the setup channel


def test_open_reply_accepted_or_refused() -> None:
    opening = INIT.step(ChannelsState(), OpenChannel(IM), 0).state
    ok = INIT.step(opening, from_peer(ChannelOpenReply(1, 0, (Tlv(0x10, b"\x02\x00"),)), False), 0)
    assert ok.state.get(1).phase is ChannelPhase.OPEN  # type: ignore[union-attr]
    # Answered: the OPEN's copies still waiting are obsolete (decision 0074).
    withdraw = WithdrawControl(1, FrameType.CHANNEL_OPEN)
    assert ok.actions == (CancelTimer("open:1"), withdraw, Notify("channel_open", 1))
    no = INIT.step(opening, from_peer(ChannelOpenReply(1, 3, ()), False), 0)
    assert (
        no.state.get(1).phase is ChannelPhase.CLOSED
        and Notify("channel_refused", 1, 3) in no.actions
        and WithdrawControl(1, FrameType.CHANNEL_OPEN) in no.actions
    )  # type: ignore[union-attr]
    # The next channel takes the next number, not the one just closed.
    assert sent(INIT.step(no.state, OpenChannel(IM), 0)) == [ChannelOpen(2, IM, (MAX_TEXT,))]


def test_reply_with_a_critical_parameter_not_understood_closes_with_reason_1() -> None:
    opening = INIT.step(ChannelsState(), OpenChannel(IM), 0).state
    step = INIT.step(opening, from_peer(ChannelOpenReply(1, 0, (Tlv(0xA0, b""),)), False), 0)
    assert sent(step) == [ChannelClose(1, 1)] and ChannelClosed(1) in step.actions


def test_open_is_retried_a_bounded_number_of_times() -> None:
    state = INIT.step(ChannelsState(), OpenChannel(IM), 0).state
    for i in range(3):
        step = INIT.step(state, TimerFired("open:1", i), i)
        assert sent(step) == [ChannelOpen(1, IM, (MAX_TEXT,))]
        state = step.state
    final = INIT.step(state, TimerFired("open:1", 9), 9)
    assert (
        final.state.get(1).phase is ChannelPhase.CLOSED
        and Notify("channel_refused", 1, None) in final.actions
    )  # type: ignore[union-attr]


def test_cannot_open_an_unsupported_profile_or_past_the_limit() -> None:
    assert INIT.step(ChannelsState(), OpenChannel(TEL), 0).actions == (Notify("channel_refused"),)
    small = Channels(ChannelConfig(False, SID, (IM_SUPPORT,), max_open=1))
    one = small.step(ChannelsState(), OpenChannel(IM), 0).state
    assert small.step(one, OpenChannel(IM), 0).actions == (Notify("channel_refused"),)


# ------------------------------------------------------------ incoming OPEN


def reply_status(
    machine: Channels, state: ChannelsState, body: ChannelOpen, me_responder: bool
) -> object:
    (reply,) = sent(machine.step(state, from_peer(body, me_responder), 0))
    return reply


def test_incoming_open_accepted_with_own_parameters() -> None:
    step = RESP.step(ChannelsState(), from_peer(ChannelOpen(5, IM, (MAX_TEXT,)), True), 0)
    assert sent(step) == [ChannelOpenReply(5, 0, (MAX_TEXT,))]
    channel = step.state.get(5)
    assert channel is not None and channel.peer_params == (MAX_TEXT,) and not channel.ours


def test_incoming_open_refusals() -> None:
    empty = ChannelsState()
    # Status 5: 0, 255, or a number in the receiver's own range (spec 7.1).
    for number in (0, 255, 128, 254):
        assert reply_status(RESP, empty, ChannelOpen(number, IM, ()), True) == ChannelOpenReply(
            number, 5, ()
        )
    assert reply_status(INIT, empty, ChannelOpen(5, IM, ()), False) == ChannelOpenReply(5, 5, ())
    assert reply_status(RESP, empty, ChannelOpen(5, TEL, ()), True) == ChannelOpenReply(5, 1, ())
    assert reply_status(RESP, empty, ChannelOpen(5, IM2, ()), True) == ChannelOpenReply(5, 2, ())
    # Spec 5.7: a critical parameter the application does not read: status 2.
    assert reply_status(
        RESP, empty, ChannelOpen(5, IM, (Tlv(0x91, b""),)), True
    ) == ChannelOpenReply(5, 2, ())
    assert reply_status(
        RESP, empty, ChannelOpen(5, IM, (Tlv(0x11, b""),)), True
    ) == ChannelOpenReply(5, 0, (MAX_TEXT,))
    # And one it reads, but not with this value (spec 10.1), critical or not.
    picky = AppSupport(
        IM, (MAX_TEXT,), frozenset({0x10}), lambda p: all(len(t.value) == 2 for t in p)
    )
    strict = Channels(ChannelConfig(True, SID, (picky,)))
    for kind, value, status in ((0x10, b"\x01", 2), (0x90, b"\x01", 2), (0x90, b"\x04\x00", 0)):
        reply = reply_status(strict, empty, ChannelOpen(5, IM, (Tlv(kind, value),)), True)
        assert reply == ChannelOpenReply(5, status, () if status else (MAX_TEXT,))
    small = Channels(ChannelConfig(True, SID, (IM_SUPPORT,), max_open=1))
    full = small.step(empty, from_peer(ChannelOpen(1, IM, ()), True), 0).state
    assert reply_status(small, full, ChannelOpen(2, IM, ()), True) == ChannelOpenReply(2, 3, ())


def test_duplicate_open_gets_the_cached_reply_and_a_conflict_gets_status_5() -> None:
    state = RESP.step(ChannelsState(), from_peer(ChannelOpen(5, IM, (MAX_TEXT,)), True), 0).state
    assert reply_status(RESP, state, ChannelOpen(5, IM, (MAX_TEXT,)), True) == ChannelOpenReply(
        5, 0, (MAX_TEXT,)
    )
    assert (
        RESP.step(state, from_peer(ChannelOpen(5, IM, ()), True), 0).state == state
    )  # no second channel
    assert reply_status(RESP, state, ChannelOpen(5, IM2, ()), True) == ChannelOpenReply(5, 5, ())


# -------------------------------------------------------------------- close


def opened(machine: Channels, me_responder: bool) -> ChannelsState:
    number = 7 if me_responder else 200
    return machine.step(
        ChannelsState(), from_peer(ChannelOpen(number, IM, ()), me_responder), 0
    ).state


def test_local_close_and_the_peers_answer() -> None:
    state = INIT.step(ChannelsState(), from_peer(ChannelOpen(200, IM, ()), False), 0).state
    step = INIT.step(state, CloseChannel(200), 0)
    assert sent(step) == [ChannelClose(200, 0)] and ChannelClosed(200) in step.actions
    assert step.state.get(200).phase is ChannelPhase.CLOSING  # type: ignore[union-attr]
    done = INIT.step(step.state, from_peer(ChannelClose(200, 0), False), 0)
    assert done.state.get(200).phase is ChannelPhase.CLOSED and sent(done) == []  # type: ignore[union-attr]
    # A late copy of that answer gets nothing back: CLOSEs never ping-pong.
    assert INIT.step(done.state, from_peer(ChannelClose(200, 0), False), 0).actions == ()


def test_peer_close_is_answered_and_its_duplicates_answered_again() -> None:
    state = opened(RESP, True)
    step = RESP.step(state, from_peer(ChannelClose(7, 2), True), 0)
    assert sent(step) == [ChannelClose(7, 2)]
    assert ChannelClosed(7) in step.actions and Notify("channel_closed", 7, 2) in step.actions
    again = RESP.step(step.state, from_peer(ChannelClose(7, 2), True), 0)
    assert sent(again) == [ChannelClose(7, 2)] and again.state == step.state


def test_close_is_retried_a_bounded_number_of_times() -> None:
    state = RESP.step(opened(RESP, True), CloseChannel(7, 1), 0).state
    for i in range(3):
        step = RESP.step(state, TimerFired("close:7", i), i)
        assert sent(step) == [ChannelClose(7, 1)]
        state = step.state
    final = RESP.step(state, TimerFired("close:7", 9), 9)
    assert final.state.get(7).phase is ChannelPhase.CLOSED and sent(final) == []  # type: ignore[union-attr]


def test_session_ending_closes_every_channel() -> None:
    state = run(
        INIT,
        ChannelsState(),
        SetupChannels(
            (ChannelRequest(IM, ()), ChannelRequest(IM, ())),
            (ChannelResult(0, ()), ChannelResult(0, ())),
        ),
        from_peer(ChannelOpen(200, IM, ()), False),
    ).state
    step = INIT.step(state, SessionEnding(), 0)
    assert [a for a in step.actions if isinstance(a, ChannelClosed)] == [
        ChannelClosed(1),
        ChannelClosed(2),
        ChannelClosed(200),
    ]
    assert sent(step) == [] and step.state.open_numbers() == []
    assert INIT.step(step.state, SessionEnding(), 0).actions == ()


# ------------------------------------------------------------- ignored input


def test_frames_and_events_that_change_nothing() -> None:
    state = opened(RESP, True)
    for event in (
        from_peer(ChannelClose(7, 0), True, sid=0x1),  # another session
        FrameReceived(
            Frame(SessionHeader(FrameType.CHANNEL_CLOSE, SID, 1, True, False), ChannelClose(7, 0))
        ),  # own DIR
        FrameReceived(Frame(SessionHeader(FrameType.LINK_PROBE, SID, 1, False, False), object())),  # type: ignore[arg-type]
        from_peer(ChannelOpenReply(7, 0, ()), True),  # a reply for a channel it did not open
        from_peer(ChannelOpenReply(99, 0, ()), True),
        from_peer(ChannelClose(99, 0), True),  # unknown channel
        TimerFired("open:7", 0),  # not opening
        TimerFired("close:7", 0),  # not closing
        TimerFired("close:99", 0),
        TimerFired("keepalive", 0),
        TimerFired("open:x", 0),
        CloseChannel(99),
        LinkLost(),  # an event for another machine
    ):
        assert RESP.step(state, event, 0) == Step(state), event
    closing = RESP.step(state, CloseChannel(7), 0).state
    assert RESP.step(closing, CloseChannel(7), 0) == Step(closing)


# ------------------------------------------------ number reuse, exactly once


def test_numbers_rotate_and_a_closed_number_waits_out_the_quarantine() -> None:
    # Record IDs restart at 0 on a new channel (spec 7.2), so a closed number
    # is not reused while late frames of the old channel may still arrive.
    small = Channels(ChannelConfig(False, SID, (IM_SUPPORT,)))
    state = ChannelsState()
    numbers = []
    for t in range(3):
        step = small.step(state, OpenChannel(IM), t)
        (body,) = sent(step)
        numbers.append(body.channel)  # type: ignore[attr-defined]
        state = small.step(
            step.state, from_peer(ChannelOpenReply(body.channel, 3, ()), False), t
        ).state  # type: ignore[attr-defined]
    assert numbers == [1, 2, 3]  # all three closed at once, yet never reused
    near_end = replace(state, last_opened=127)
    wrapped = small.step(near_end, OpenChannel(IM), 10)
    assert sent(wrapped) == [ChannelOpen(4, IM, (MAX_TEXT,))]  # 1-3 still in quarantine
    later = small.step(near_end, OpenChannel(IM), 600_002)
    assert sent(later) == [ChannelOpen(1, IM, (MAX_TEXT,))]  # quarantine over


def test_no_number_left_refuses_locally() -> None:

    taken = {n: Channel(n, IM, ChannelPhase.CLOSED, True, closed_ms=0) for n in range(1, 128)}
    state = ChannelsState(MappingProxyType(taken), last_opened=5)
    big = Channels(ChannelConfig(False, SID, (IM_SUPPORT,), max_open=200))
    assert big.step(state, OpenChannel(IM), 1_000).actions == (Notify("channel_refused"),)
    unknown_time = ChannelsState(MappingProxyType({1: Channel(1, IM, ChannelPhase.CLOSED, True)}))
    assert sent(big.step(unknown_time, OpenChannel(IM), 0)) == [ChannelOpen(2, IM, (MAX_TEXT,))]


def test_session_ending_reports_each_channel_exactly_once() -> None:
    state = run(
        INIT,
        ChannelsState(),
        SetupChannels(
            (ChannelRequest(IM, ()), ChannelRequest(IM, ())),
            (ChannelResult(0, ()), ChannelResult(0, ())),
        ),
        OpenChannel(IM),  # channel 3, still opening
    ).state
    closing = INIT.step(state, CloseChannel(2), 0)  # reported now
    assert [a for a in closing.actions if isinstance(a, ChannelClosed)] == [ChannelClosed(2)]
    ending = INIT.step(closing.state, SessionEnding(), 0)
    reported = [a.number for a in ending.actions if isinstance(a, ChannelClosed)]
    assert reported == [1, 3]  # open and opening; channel 2 is not reported twice


# ---------------------------------------------------------- decision 0074


def test_an_incoming_open_respects_the_reuse_quarantine() -> None:
    # The responder closed channel 7; an OPEN for 7 within 600 s is refused, so no
    # late frame of the old lifetime can reach a new one; after it, it opens.
    from pyrsos.codec.frames import ChannelClose, ChannelOpenReply
    from pyrsos.codec.registry import ChannelStatus
    from pyrsos.state.channels import REUSE_QUARANTINE_MS

    state = opened(RESP, True)
    closed = RESP.step(state, from_peer(ChannelClose(7, 0), True), 1_000).state
    again = RESP.step(closed, from_peer(ChannelOpen(7, IM, ()), True), 2_000)
    in_use = ChannelStatus.CHANNEL_NUMBER_IN_USE_OR_OUT_OF_RANGE
    assert sent(again) == [ChannelOpenReply(7, in_use, ())]
    assert again.state.get(7).phase is ChannelPhase.CLOSED  # type: ignore[union-attr]
    later = RESP.step(closed, from_peer(ChannelOpen(7, IM, ()), True), 1_000 + REUSE_QUARANTINE_MS)
    assert later.state.get(7).phase is ChannelPhase.OPEN  # type: ignore[union-attr]


def test_a_refused_open_answers_its_duplicates_from_its_cache() -> None:
    # Spec 9.3: a duplicate OPEN gets the reply its transaction got, even if the
    # answer would now be different; after the cache, it is decided afresh.
    from pyrsos.codec.frames import ChannelOpenReply
    from pyrsos.codec.registry import ChannelStatus
    from pyrsos.state.channels import REFUSAL_CACHE_MS

    tight = Channels(ChannelConfig(True, SID, (IM_SUPPORT,), max_open=1))
    state = opened(tight, True)  # channel 7 takes the only slot
    refused = tight.step(state, from_peer(ChannelOpen(9, IM, ()), True), 1_000)
    limit = ChannelOpenReply(9, ChannelStatus.RESOURCE_LIMIT, ())
    assert sent(refused) == [limit]
    from pyrsos.codec.frames import ChannelClose

    freed = tight.step(refused.state, from_peer(ChannelClose(7, 0), True), 1_500).state
    duplicate = tight.step(freed, from_peer(ChannelOpen(9, IM, ()), True), 2_000)
    assert sent(duplicate) == [limit]  # the transaction's answer, not a new one
    fresh = tight.step(freed, from_peer(ChannelOpen(9, IM, ()), True), 1_000 + REFUSAL_CACHE_MS)
    assert fresh.state.get(9).phase is ChannelPhase.OPEN  # type: ignore[union-attr]


def test_completed_transactions_withdraw_their_waiting_copies() -> None:
    # Our CLOSE answered by the peer's: its retries still queued are obsolete. An
    # OPEN that runs out of retries likewise.
    from pyrsos.codec.frames import ChannelClose

    state = INIT.step(ChannelsState(), OpenChannel(IM), 0).state
    state = INIT.step(state, from_peer(ChannelOpenReply(1, 0, ()), False), 0).state
    closing = INIT.step(state, CloseChannel(1), 10).state
    answered = INIT.step(closing, from_peer(ChannelClose(1, 0), False), 20)
    assert WithdrawControl(1, FrameType.CHANNEL_CLOSE) in answered.actions
    opening = INIT.step(ChannelsState(), OpenChannel(IM), 0).state
    for n in range(10):
        step = INIT.step(opening, TimerFired("open:1", 1_000 * (n + 1)), 1_000 * (n + 1))
        opening = step.state
        if WithdrawControl(1, FrameType.CHANNEL_OPEN) in step.actions:
            break
    else:
        raise AssertionError("an OPEN out of retries withdrew nothing")
