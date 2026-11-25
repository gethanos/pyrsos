# SPDX-License-Identifier: AGPL-3.0-or-later
"""Record receiver: spec 7.2, 7.3 and decisions 0033, 0037 (T4.2)."""

import random

from pyrsos.codec import Frame, SessionHeader
from pyrsos.codec.frames import LinkProbe, RecordFragment, RecordSingle
from pyrsos.codec.registry import FrameType
from pyrsos.state import (
    CancelTimer,
    ChannelGone,
    ChannelUp,
    Final,
    FrameReceived,
    LinkLost,
    RaiseError,
    ReceiverConfig,
    ReceiverState,
    RecordComplete,
    RecordReceiver,
    SessionEnding,
    StartTimer,
    Status,
    Step,
    TimerFired,
)

SID = 0x3A7C51E2
CFG = ReceiverConfig(SID, responder=True, max_record=4096)
RX = RecordReceiver(CFG)


def opened(*channels: int, machine: RecordReceiver = RX) -> ReceiverState:
    state = ReceiverState()
    for ch in channels or (1,):
        state = machine.step(state, ChannelUp(ch), 0).state
    return state


def single(
    rid: int, data: bytes, channel: int = 1, responder: bool = False, sid: int = SID
) -> FrameReceived:
    header = SessionHeader(FrameType.RECORD_SINGLE, sid, 1, responder, False)
    return FrameReceived(Frame(header, RecordSingle(channel, rid, data)))


def frag(rid: int, index: int, count: int, data: bytes, channel: int = 1) -> FrameReceived:
    header = SessionHeader(FrameType.RECORD_FRAGMENT, SID, 1, False, False)
    return FrameReceived(Frame(header, RecordFragment(channel, rid, index, count, data)))


def feed(
    state: ReceiverState, *events: object, machine: RecordReceiver = RX, now: int = 0
) -> Step[ReceiverState]:
    actions: list[object] = []
    for event in events:
        step = machine.step(state, event, now)  # type: ignore[arg-type]
        state, actions = step.state, [*actions, *step.actions]
    return Step(state, tuple(actions))  # type: ignore[arg-type]


def complete(step: Step[ReceiverState]) -> list[RecordComplete]:
    return [a for a in step.actions if isinstance(a, RecordComplete)]


def rejected(reason: int) -> Final:
    return Final(Status.REJECTED, reason)


# ----------------------------------------------------------------- basics


def test_a_single_record_is_delivered_once() -> None:
    step = feed(opened(), single(0, b"hello"), single(0, b"hello"))
    assert complete(step) == [RecordComplete(1, 0, b"hello")]
    assert step.state.status(1, 0) == Final(Status.RECEIVED)
    assert step.state.changed == ((1, 0),)  # reported again, never redelivered


def test_fragments_in_any_order_with_duplicates() -> None:
    data = bytes(random.Random(1).randrange(256) for _ in range(300 * 10))
    pieces = [data[i * 10 : (i + 1) * 10] for i in range(300)]
    order = list(range(300)) + [3, 77, 299]
    random.Random(2).shuffle(order)
    step = feed(opened(), *(frag(0, i, 300, pieces[i]) for i in order))
    assert complete(step) == [RecordComplete(1, 0, data)]  # once, in index order
    assert step.state.held_bytes == 3000 and step.state.incomplete() == 0
    assert CancelTimer("reassembly:1:0") in step.actions


def test_progress_is_visible_while_incomplete() -> None:
    step = feed(opened(), frag(5, 2, 4, b"c"), frag(5, 0, 4, b"a"))
    assert step.state.status(1, 5) == frozenset({0, 2})
    assert step.state.changed[0] == (1, 5)
    assert StartTimer("reassembly:1:5", 300_000) in step.actions
    assert step.state.status(1, 99) is None


# ----------------------------------------------------------------- limits


def test_conflicting_bytes_or_count_reject_the_record() -> None:
    bytes_ = feed(opened(), frag(0, 0, 3, b"a"), frag(0, 0, 3, b"X"))
    assert bytes_.state.status(1, 0) == rejected(0x02) and bytes_.state.held_bytes == 0
    count = feed(opened(), frag(0, 0, 3, b"a"), frag(0, 1, 4, b"b"))
    assert count.state.status(1, 0) == rejected(0x02)


def test_size_limits_before_and_at_overflow() -> None:
    small = RecordReceiver(ReceiverConfig(SID, True, max_record=10))
    before = feed(opened(machine=small), frag(0, 0, 11, b"a"), machine=small)
    assert before.state.status(1, 0) == rejected(0x01) and before.state.held_bytes == 0
    at = feed(
        opened(machine=small), frag(1, 0, 2, b"123456"), frag(1, 1, 2, b"12345"), machine=small
    )
    assert at.state.status(1, 1) == rejected(0x01) and at.state.held_bytes == 0
    big_single = feed(opened(machine=small), single(2, b"x" * 11), machine=small)
    assert big_single.state.status(1, 2) == rejected(0x01) and complete(big_single) == []


def test_incomplete_record_and_byte_budgets() -> None:
    tight = RecordReceiver(ReceiverConfig(SID, True, 4096, max_incomplete=2, reassembly_bytes=8))
    state = feed(
        opened(machine=tight), frag(0, 0, 2, b"a"), frag(1, 0, 2, b"b"), machine=tight
    ).state
    third = feed(state, frag(2, 0, 2, b"c"), machine=tight)
    assert third.state.status(1, 2) == rejected(0x84)  # retryable
    full = feed(state, frag(0, 1, 2, b"1234567"), machine=tight)
    assert full.state.status(1, 0) == rejected(0x84)
    assert full.state.held_bytes == 1  # record 1's fragment only
    single_full = feed(opened(machine=tight), single(0, b"123456789"), machine=tight)
    assert single_full.state.status(1, 0) == rejected(0x84)


def test_incomplete_records_expire_without_progress() -> None:
    state = feed(opened(), frag(0, 0, 2, b"a")).state
    expired = RX.step(state, TimerFired("reassembly:1:0", 300_000), 300_000)
    assert expired.state.status(1, 0) == rejected(0x84) and expired.state.held_bytes == 0
    assert (
        RX.step(expired.state, TimerFired("reassembly:1:0", 300_001), 300_001).state
        == expired.state
    )


# ------------------------------------------------------- record-ID window


def test_window_new_finished_violation_and_stale() -> None:
    state = feed(opened(), single(10, b"x")).state
    far = RX.step(state, single(10 + 257, b"y"), 0)
    assert len(far.actions) == 1 and isinstance(far.actions[0], RaiseError)
    assert far.actions[0].code == 0x0005 and far.state == state
    ahead = feed(state, single(10 + 256, b"y"))
    assert complete(ahead) == [RecordComplete(1, 266, b"y")]
    finished = RX.step(ahead.state, single(10, b"x"), 0)  # still cached: reported again
    assert complete(finished) == [] and finished.state.changed[0] == (1, 10)
    stale = RX.step(ahead.state, single(9, b"z"), 0)  # 257 behind, never seen: stale
    assert stale == Step(ahead.state)


def test_records_whose_frames_arrive_out_of_order_are_not_stale() -> None:
    # Decision 0037: record 6 arrives before record 5; 5 was never seen and is
    # still within the window, so it is a new record, not a stale one.
    step = feed(opened(), single(6, b"six"), single(5, b"five"), single(5, b"five"))
    assert complete(step) == [RecordComplete(1, 6, b"six"), RecordComplete(1, 5, b"five")]


def test_the_finished_cache_keeps_the_newest_256() -> None:
    state = opened()
    for rid in range(300):
        state = RX.step(state, single(rid, b"r"), 0).state
    records = state.records(1)
    assert len(records.finished) == 256 and 0 not in records.finished and 299 in records.finished
    again = RX.step(state, single(299, b"r"), 0)
    assert complete(again) == []


# ------------------------------------------------------------- channels


def test_records_on_a_channel_that_is_not_open_are_rejected() -> None:
    step = feed(opened(), single(0, b"x", channel=9))
    assert step.state.status(9, 0) == rejected(0x03) and complete(step) == []


def test_closing_a_channel_ends_its_records_in_flight() -> None:
    state = feed(opened(1, 2), frag(0, 0, 2, b"a"), frag(0, 0, 2, b"b", channel=2)).state
    gone = RX.step(state, ChannelGone(1), 0)
    assert gone.state.status(1, 0) == rejected(0x03)
    assert gone.state.status(2, 0) == frozenset({0})
    assert 1 not in gone.state.open and CancelTimer("reassembly:1:0") in gone.actions


def test_session_end_discards_everything() -> None:
    state = feed(opened(), frag(0, 0, 2, b"a")).state
    ended = RX.step(state, SessionEnding(), 0)
    assert ended.state == ReceiverState() and ended.actions == (CancelTimer("reassembly:1:0"),)


def test_frames_for_others_change_nothing() -> None:
    state = opened()
    for event in (
        single(0, b"x", responder=True),  # this station's own DIR
        single(0, b"x", sid=1),
        FrameReceived(
            Frame(SessionHeader(FrameType.LINK_PROBE, SID, 1, False, True), LinkProbe(1, 0, 0))
        ),
        TimerFired("reassembly:1:3", 0),
        TimerFired("other", 0),
        LinkLost(),  # an event for another machine
    ):
        assert RX.step(state, event, 0) == Step(state), event  # type: ignore[arg-type]


# ------------------------------------------- window edges and wraparound


def test_window_edges() -> None:
    # Spec 7.2 with decision 0037: serial arithmetic modulo 65536.
    state = feed(opened(), single(1000, b"n")).state
    assert complete(RX.step(state, single(1000 + 256, b"a"), 0)) != []  # 256 ahead: new
    far = RX.step(state, single(1000 + 257, b"b"), 0)  # 257 ahead: violation
    assert isinstance(far.actions[0], RaiseError)
    assert complete(RX.step(state, single(1000 - 255, b"c"), 0)) != []  # 255 behind, unseen: new
    assert RX.step(state, single(1000 - 256, b"d"), 0) == Step(state)  # 256 behind: stale


def test_records_across_the_wrap_in_mixed_order() -> None:
    order = [65535, 1, 65534, 0, 1, 65535]  # with repeats
    step = feed(opened(), *(single(rid, rid.to_bytes(2, "big")) for rid in order))
    delivered = [(c.record_id, c.data) for c in complete(step)]
    assert delivered == [(rid, rid.to_bytes(2, "big")) for rid in (65535, 1, 65534, 0)]
    assert step.state.records(1).newest == 1


def test_stale_after_the_wrap() -> None:
    state = feed(opened(), single(65500, b"x"), single(200, b"y")).state  # 236 ahead across 0
    assert state.records(1).newest == 200
    assert RX.step(state, single(65400, b"z"), 0) == Step(state)  # 336 behind: stale
    assert complete(RX.step(state, single(65501, b"w"), 0)) != []  # 235 behind, unseen: new
