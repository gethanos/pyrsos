# SPDX-License-Identifier: AGPL-3.0-or-later
"""Record receiver: spec 7.2, 7.3 and decisions 0033, 0037 (T4.2)."""

import random
from dataclasses import replace

from pyrsos.codec import Frame, SessionHeader
from pyrsos.codec.frames import (
    AckAccepted,
    AckPartial,
    AckReceived,
    AckRejected,
    LinkProbe,
    RecordAck,
    RecordFragment,
    RecordSingle,
)
from pyrsos.codec.packing import packed
from pyrsos.codec.registry import FrameType
from pyrsos.state import (
    Acknowledge,
    AppAnswer,
    CancelTimer,
    ChannelGone,
    ChannelUp,
    Final,
    FrameReceived,
    FrameSent,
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
    rid: int,
    data: bytes,
    channel: int = 1,
    responder: bool = False,
    sid: int = SID,
    packed: bool = False,
) -> FrameReceived:
    header = SessionHeader(FrameType.RECORD_SINGLE, sid, 1, responder, False, packed)
    return FrameReceived(Frame(header, RecordSingle(channel, rid, data)))


def frag(
    rid: int, index: int, count: int, data: bytes, channel: int = 1, packed: bool = False
) -> FrameReceived:
    header = SessionHeader(FrameType.RECORD_FRAGMENT, SID, 1, False, False, packed)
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
    # No free slot: the new record is dropped unseen, to be retried (decision 0040).
    assert third.state.status(1, 2) is None and third.state.records(1).seen == frozenset({0, 1})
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


def test_the_finished_cache_keeps_the_newest_256_final_statuses() -> None:
    # Decision 0072: records still with the application are never evicted, so their
    # answers or timeouts always release their bytes; final statuses beyond 256 are.
    roomy = RecordReceiver(ReceiverConfig(SID, True, 4096, initial_credit=1_000))
    state = opened(machine=roomy)
    for rid in range(300):
        state = roomy.step(state, single(rid, b"r"), 0).state
    assert len(state.records(1).finished) == 300 and state.held_bytes == 300  # all held
    for rid in range(300):  # the application answers, oldest first
        state = roomy.step(state, AppAnswer(1, rid, accepted=True), 1).state
    records = state.records(1)
    assert state.held_bytes == 0  # every byte released, the oldest included
    assert len(records.finished) == 256 and 0 not in records.finished and 299 in records.finished
    again = roomy.step(state, single(299, b"r"), 2)
    assert complete(again) == []


def test_a_closing_channel_withdraws_records_waiting_for_the_application() -> None:
    # Spec 7.1 (revision 12), decision 0072: undecided records end REJECTED 0x03 and
    # their bytes are released; an accepted record stays ACCEPTED.
    from pyrsos.state import ChannelGone, RecordWithdrawn

    state = opened()
    state = RX.step(state, single(0, b"kept"), 0).state
    state = RX.step(state, AppAnswer(1, 0, accepted=True), 1).state
    state = RX.step(state, single(1, b"waiting"), 2).state
    gone = RX.step(state, ChannelGone(1), 3)
    assert RecordWithdrawn(1, 1) in gone.actions and gone.state.held_bytes == 0
    assert RecordWithdrawn(1, 0) not in gone.actions  # accepted: nothing to withdraw
    late = RX.step(gone.state, AppAnswer(1, 1, accepted=True), 4)
    assert late.state == gone.state and late.actions == ()  # the late answer finds nothing


# ------------------------------------------------------------- channels


def test_records_on_a_channel_that_is_not_open_are_rejected() -> None:
    step = feed(opened(), single(0, b"x", channel=9))
    assert step.state.status(9, 0) == rejected(0x03) and complete(step) == []


def test_closing_a_channel_ends_its_records_in_flight() -> None:
    state = feed(opened(1, 2), frag(0, 0, 2, b"a"), frag(0, 0, 2, b"b", channel=2)).state
    gone = RX.step(state, ChannelGone(1), 0)
    assert gone.state.status(2, 0) == frozenset({0})  # the other channel is untouched
    assert 1 not in gone.state.open and CancelTimer("reassembly:1:0") in gone.actions
    assert gone.state.held_bytes == len(b"b")  # channel 1's fragment released
    assert 1 not in gone.state.channels  # its history ends with it (decision 0074)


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


# -------------------------------------------------- acknowledgement (T4.3)


def polled(rid: int, data: bytes) -> FrameReceived:
    header = SessionHeader(FrameType.RECORD_SINGLE, SID, 1, False, True)
    return FrameReceived(Frame(header, RecordSingle(1, rid, data)))


def acks(step: Step[ReceiverState]) -> list[RecordAck]:
    return [f.body for a in step.actions if isinstance(a, Acknowledge) for f in a.frames]  # type: ignore[misc]


def probe() -> FrameReceived:
    return FrameReceived(
        Frame(SessionHeader(FrameType.LINK_PROBE, SID, 2, False, True), LinkProbe(1, 0, 0))
    )


def test_a_polled_record_frame_is_answered() -> None:
    step = feed(opened(), single(0, b"quiet"), polled(1, b"polled"))
    (ack,) = acks(step)
    assert ack.entries == (AckReceived(1, 1), AckReceived(1, 0))  # newest change first
    assert ack.credit == RX.credit(step.state) == (256 * 1024 - 11) // 236
    assert acks(feed(opened(), single(0, b"quiet"))) == []  # no POLL: no ACK yet


def test_a_partial_entry_reports_every_fragment_held() -> None:
    # Decision 0118: those before the first gap too, or a sender that lost an earlier
    # RECORD_ACK sends them again.
    held = (*range(12), 13, 40)
    entry = RX.entry(feed(opened(), *(frag(0, i, 60, b"x") for i in held)).state, 1, 0)
    assert isinstance(entry, AckPartial) and entry.held() == held
    assert entry.base == 0 and len(entry.bitmap) == 6  # no further than the last one held
    late = (*range(100), 101, 299)  # 256 from the last one held, not from the gap
    entry = RX.entry(feed(opened(), *(frag(0, i, 300, b"x") for i in late)).state, 1, 0)
    assert isinstance(entry, AckPartial) and (entry.base, len(entry.bitmap)) == (48, 32)
    assert entry.held() == late[48:]
    first = RX.entry(feed(opened(), frag(0, 0, 60, b"x")).state, 1, 0)
    assert isinstance(first, AckPartial) and first.bitmap == b"\x01"


def test_a_partial_entry_starts_no_later_than_the_first_gap() -> None:
    state = feed(opened(), *(frag(0, i, 300, b"x") for i in (*range(10), 20, 299))).state
    entry = RX.entry(state, 1, 0)
    assert isinstance(entry, AckPartial) and entry.base == 8 and len(entry.bitmap) == 32
    assert entry.held() == (8, 9, 20)  # 299 lies beyond this entry's 256 fragments
    short = feed(opened(), *(frag(1, i, 10, b"y") for i in (0, 1, 2, 4, 9))).state
    tail = RX.entry(short, 1, 1)
    assert isinstance(tail, AckPartial) and tail.base == 0 and tail.bitmap == bytes([0b10111, 0b10])


def test_acks_split_at_16_entries_and_at_the_mtu() -> None:
    many = feed(opened(), *(single(rid, b"r") for rid in range(19)), polled(19, b"r"))
    assert [len(a.entries) for a in acks(many)] == [16, 4]
    partials = feed(opened(), *(frag(rid, i, 300, b"p") for rid in range(7) for i in (0, 255)))
    big = RX.step(partials.state, probe(), 0)
    assert [len(a.entries) for a in acks(big)] == [6, 1]  # 39-byte entries, 256-byte MTU


def test_only_reported_states_leave_the_change_list() -> None:
    step = feed(opened(), frag(0, 0, 2, b"a"), polled(1, b"b"))
    (frame,) = [f for a in step.actions if isinstance(a, Acknowledge) for f in a.frames]
    moved = RX.step(step.state, frag(0, 1, 2, b"c"), 0).state  # record 0 completes meanwhile
    after = RX.step(moved, FrameSent(frame), 0).state
    assert after.changed == ((1, 0),)  # its PARTIAL entry is out of date; it stays
    assert RX.step(moved, FrameSent(Frame(frame.header, LinkProbe(1, 0, 0))), 0).state == moved


def test_a_probe_is_answered_with_everything_still_open() -> None:
    state = feed(opened(), frag(0, 0, 2, b"a"), single(1, b"b"), single(2, b"c")).state
    state = RX.step(state, AppAnswer(1, 2, accepted=True), 1_000).state
    state = replace_changed(state)
    (ack,) = acks(RX.step(state, probe(), 2_000))
    assert set(ack.entries) == {AckPartial(1, 0, 0, b"\x01"), AckReceived(1, 1), AckAccepted(1, 2)}
    late = RX.step(state, probe(), 1_000 + 300_000)
    assert AckAccepted(1, 2) not in acks(late)[0].entries  # older finals are not repeated
    assert acks(RX.step(opened(), probe(), 0)) == []  # nothing open: no ACK


def replace_changed(state: ReceiverState) -> ReceiverState:
    return replace(state, changed=())


def test_the_application_answer_releases_bytes_and_is_reported() -> None:
    state = feed(opened(), single(0, b"12345"), single(1, b"678")).state
    assert state.held_bytes == 8
    ok = RX.step(state, AppAnswer(1, 0, accepted=True), 10)
    assert ok.state.status(1, 0) == Final(Status.ACCEPTED) and ok.state.held_bytes == 3
    assert AckAccepted(1, 0) in acks(ok)[0].entries
    no = RX.step(ok.state, AppAnswer(1, 1, accepted=False, reason=0x91), 11)
    assert no.state.status(1, 1) == Final(Status.REJECTED, 0x91) and no.state.held_bytes == 0
    assert AckRejected(1, 1, 0x91) in acks(no)[0].entries
    default = RX.step(state, AppAnswer(1, 1, accepted=False), 12).state
    assert default.status(1, 1) == Final(Status.REJECTED, 0x10)
    assert RX.step(ok.state, AppAnswer(1, 0, accepted=False), 13).state == ok.state  # already final
    assert RX.step(state, AppAnswer(1, 9, accepted=True), 13).state == state  # unknown


def test_unknown_records_have_no_entry() -> None:
    assert RX.entry(opened(), 1, 42) is None


# ------------------------------------------- application timeout (T4.4)


def test_the_application_has_a_deadline() -> None:
    step = feed(opened(), single(0, b"wait"), now=1_000)
    assert StartTimer("application:1:0", 31_000) in step.actions
    late = RX.step(step.state, TimerFired("application:1:0", 31_000), 31_000)
    assert late.state.status(1, 0) == rejected(0x84) and late.state.held_bytes == 0
    assert AckRejected(1, 0, 0x84) in acks(late)[0].entries  # reported at once (spec 7.5)
    answered = RX.step(step.state, AppAnswer(1, 0, accepted=True), 5_000)
    assert CancelTimer("application:1:0") in answered.actions
    after = RX.step(answered.state, TimerFired("application:1:0", 31_000), 31_000)
    assert after.state.status(1, 0) == Final(Status.ACCEPTED)  # the late timer changes nothing
    fragmented = feed(opened(), frag(0, 0, 2, b"a"), frag(0, 1, 2, b"b"), now=2_000)
    assert StartTimer("application:1:0", 32_000) in fragmented.actions


# ------------------------------------------------------------ credit (T4.5)


def test_credit_counts_bytes_and_keeps_new_records_within_the_slots() -> None:
    two = RecordReceiver(ReceiverConfig(SID, True, 4096, max_incomplete=2, initial_credit=100))
    empty = opened(machine=two)
    assert two.credit(empty) == 256 * 1024 // 236
    full = feed(empty, frag(0, 0, 5, b"a"), frag(1, 0, 3, b"b"), machine=two).state
    assert two.credit(full) == 4 + 2  # only the fragments the two records still miss
    tiny = RecordReceiver(ReceiverConfig(SID, True, 4096, reassembly_bytes=500))
    assert tiny.credit(opened(machine=tiny)) == 2  # 500 bytes: two full fragments


def test_new_records_beyond_the_advertised_credit_are_not_acknowledged() -> None:
    small = RecordReceiver(ReceiverConfig(SID, True, 4096, initial_credit=2))
    state = feed(opened(machine=small), single(0, b"a"), frag(1, 0, 3, b"b"), machine=small).state
    beyond = small.step(state, single(2, b"c"), 0)
    assert beyond.state == state  # dropped, not admitted, not reported (F02)
    going_on = small.step(state, frag(1, 1, 3, b"d"), 0)  # an admitted record continues
    assert going_on.state.status(1, 1) == frozenset({0, 1})
    ack = Frame(
        SessionHeader(FrameType.RECORD_ACK, SID, 0, True, False), RecordAck(5, (AckReceived(1, 0),))
    )
    renewed = small.step(state, FrameSent(ack), 0).state
    assert (renewed.advertised, renewed.used) == (5, 0)
    assert complete(small.step(renewed, single(2, b"c"), 0)) == [RecordComplete(1, 2, b"c")]
    from pyrsos.codec.frames import LinkProbeReply

    probe_reply = Frame(
        SessionHeader(FrameType.LINK_PROBE_REPLY, SID, 0, True, False),
        LinkProbeReply(1, 0, 0, None, 9),
    )
    assert small.step(state, FrameSent(probe_reply), 0).state.advertised == 9


def test_a_record_dropped_for_want_of_a_slot_returns_cleanly() -> None:
    # Decision 0040: the dropped record leaves no state; once a slot frees, its
    # retransmitted fragments open it normally and it is delivered once.
    one = RecordReceiver(ReceiverConfig(SID, True, 4096, max_incomplete=1, initial_credit=100))
    state = feed(opened(machine=one), frag(0, 0, 2, b"a"), machine=one).state
    dropped = one.step(state, frag(1, 0, 2, b"x"), 0)
    assert dropped.state == state and 1 not in dropped.state.records(1).seen
    freed = one.step(state, frag(0, 1, 2, b"b"), 0)  # record 0 completes: its slot frees
    assert complete(freed) == [RecordComplete(1, 0, b"ab")]
    back = feed(
        freed.state, frag(1, 0, 2, b"x"), frag(1, 1, 2, b"y"), frag(1, 1, 2, b"y"), machine=one
    )
    assert complete(back) == [RecordComplete(1, 1, b"xy")]  # once


# ------------------------------------------------------------- RECORD_CANCEL


def cancel(rid: int, channel: int = 1) -> FrameReceived:
    from pyrsos.codec.frames import RecordCancel

    header = SessionHeader(FrameType.RECORD_CANCEL, SID, 9, False, True)
    return FrameReceived(Frame(header, RecordCancel(channel, rid)))


def test_cancel_discards_partial_state() -> None:
    state = feed(opened(), frag(0, 0, 3, b"abc")).state
    step = RX.step(state, cancel(0), 10)
    assert step.state.status(1, 0) == rejected(0x05) and step.state.held_bytes == 0
    assert CancelTimer("reassembly:1:0") in step.actions
    assert AckRejected(1, 0, 0x05) in acks(step)[0].entries


def test_cancel_of_a_record_the_application_holds_or_accepted() -> None:
    from pyrsos.state import RecordWithdrawn

    held = feed(opened(), single(0, b"held")).state
    step = RX.step(held, cancel(0), 10)
    assert step.state.status(1, 0) == rejected(0x05) and step.state.held_bytes == 0
    assert RecordWithdrawn(1, 0) in step.actions
    assert RX.step(step.state, AppAnswer(1, 0, accepted=True), 20).state == step.state  # too late
    accepted = RX.step(held, AppAnswer(1, 0, accepted=True), 5).state
    kept = RX.step(accepted, cancel(0), 10)
    assert kept.state.status(1, 0) == Final(Status.ACCEPTED)
    assert AckAccepted(1, 0) in acks(kept)[0].entries


def test_cancel_of_a_record_never_seen_and_edge_cases() -> None:
    state = feed(opened(), single(10, b"x")).state
    unseen = RX.step(state, cancel(11), 10)
    assert unseen.state.status(1, 11) == rejected(0x05)
    late = RX.step(unseen.state, single(11, b"late"), 20)
    assert complete(late) == []  # its late fragment is not delivered
    far = RX.step(state, cancel(10 + 300), 10)
    assert isinstance(far.actions[0], RaiseError)
    assert RX.step(state, cancel(10 - 300), 10) == Step(state)  # stale
    assert RX.step(state, cancel(0, channel=9), 10) == Step(state)  # channel not open


# ------------------- invariant: every record has exactly one ending (0041, 0042)


def test_invariant_one_ending_repeated_cancel() -> None:
    from pyrsos.state import RecordWithdrawn

    held = feed(opened(), single(0, b"held")).state
    first = RX.step(held, cancel(0), 10)
    again = RX.step(first.state, cancel(0), 20)
    assert [a for a in first.actions if isinstance(a, RecordWithdrawn)] == [RecordWithdrawn(1, 0)]
    assert not any(isinstance(a, RecordWithdrawn) for a in again.actions)  # told once
    assert again.state.status(1, 0) == rejected(0x05)
    assert AckRejected(1, 0, 0x05) in acks(again)[0].entries  # the same answer again


def test_invariant_one_ending_answer_against_timeout() -> None:
    held = feed(opened(), single(0, b"held"), now=0).state
    timed_out = RX.step(held, TimerFired("application:1:0", 30_000), 30_000).state
    late_answer = RX.step(timed_out, AppAnswer(1, 0, accepted=True), 30_001).state
    assert late_answer.status(1, 0) == rejected(0x84)  # the timeout came first
    answered = RX.step(held, AppAnswer(1, 0, accepted=True), 29_999).state
    late_timer = RX.step(answered, TimerFired("application:1:0", 30_000), 30_000).state
    assert late_timer.status(1, 0) == Final(Status.ACCEPTED)  # the answer came first


# ------------------------------------------------------- decision 0076


def test_a_duplicate_record_frame_goes_into_the_next_ack_without_redelivery() -> None:
    # Spec 9.3 (finding 13): no redelivery; the record is reported again, at once
    # when the repeat polls.
    from pyrsos.state import DuplicateReceived

    state = RX.step(opened(), single(0, b"hi"), 0).state
    state = RX.step(state, AppAnswer(1, 0, accepted=True), 1).state
    header = SessionHeader(FrameType.RECORD_SINGLE, SID, 1, False, True)  # polled
    repeat = DuplicateReceived(Frame(header, RecordSingle(1, 0, b"hi")))
    step = RX.step(state, repeat, 2)
    assert complete(step) == []  # never delivered again
    (ack,) = acks(step)
    assert any(getattr(e, "record_id", None) == 0 for e in ack.entries)
    unknown = DuplicateReceived(Frame(header, RecordSingle(1, 5, b"x")))
    assert RX.step(state, unknown, 3).actions == ()


def test_a_duplicate_cancel_gets_the_current_final_status() -> None:
    from pyrsos.codec.frames import AckRejected, RecordCancel
    from pyrsos.state import DuplicateReceived

    header = SessionHeader(FrameType.RECORD_CANCEL, SID, 1, False, True)
    cancel = Frame(header, RecordCancel(1, 0))
    state = RX.step(opened(), FrameReceived(cancel), 0).state  # answered 0x05 once
    step = RX.step(state, DuplicateReceived(cancel), 1)
    (ack,) = acks(step)
    assert AckRejected(1, 0, 0x05) in ack.entries


# ------------------------------------------------------------ packed records


def test_a_packed_record_is_unpacked_for_the_application() -> None:
    record = b"power out, water on. " * 40
    data = packed(record)
    assert data is not None
    step = feed(opened(), single(0, data, packed=True))
    assert complete(step) == [RecordComplete(1, 0, record)]
    assert step.state.held_bytes == len(record)  # what the application holds
    parts = [data[:10], data[10:20], data[20:]]
    step = feed(opened(), *(frag(0, i, 3, parts[i], packed=True) for i in (2, 0, 1)))
    assert complete(step) == [RecordComplete(1, 0, record)]
    assert step.state.held_bytes == len(record) and step.state.incomplete() == 0
    assert CancelTimer("reassembly:1:0") in step.actions
    done = feed(step.state, AppAnswer(1, 0, True))
    assert done.state.held_bytes == 0


def test_the_limits_are_those_of_the_record_itself() -> None:
    long = packed(bytes(4_097))
    assert long is not None
    step = feed(opened(), single(0, long, packed=True))
    assert step.state.status(1, 0) == rejected(0x01) and complete(step) == []
    step = feed(
        opened(), frag(0, 0, 2, long[:5], packed=True), frag(0, 1, 2, long[5:], packed=True)
    )
    assert step.state.status(1, 0) == rejected(0x01) and step.state.held_bytes == 0
    small = RecordReceiver(replace(CFG, reassembly_bytes=1_000))
    data = packed(bytes(2_000))
    assert data is not None
    step = feed(opened(machine=small), single(0, data, packed=True), machine=small)
    assert step.state.status(1, 0) == rejected(0x84) and step.state.held_bytes == 0


def test_a_packed_record_that_is_damaged_or_mixed_is_rejected() -> None:
    step = feed(opened(), single(0, b"no stream at all", packed=True))
    assert step.state.status(1, 0) == rejected(0x02) and complete(step) == []
    mixed = feed(opened(), frag(0, 0, 2, b"x", packed=True), frag(0, 1, 2, b"y"))
    assert mixed.state.status(1, 0) == rejected(0x02) and mixed.state.held_bytes == 0
