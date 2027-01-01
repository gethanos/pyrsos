# SPDX-License-Identifier: AGPL-3.0-or-later
"""Record sender: spec 7.2, 7.4, 7.6, A.4 and decision 0033 (T4.1)."""

import random
from dataclasses import replace

import pytest

from pyrsos.codec import Frame, SessionHeader
from pyrsos.codec.frames import (
    AckAccepted,
    AckPartial,
    AckReceived,
    AckRejected,
    LinkProbe,
    RecordAck,
    RecordSingle,
)
from pyrsos.codec.packing import unpacked
from pyrsos.codec.registry import FrameType
from pyrsos.state import (
    CancelTimer,
    ChannelGone,
    FrameNotSent,
    FrameReceived,
    FrameSent,
    Outcome,
    RecordDone,
    RecordRefused,
    RecordSender,
    Rtt,
    SenderConfig,
    SenderState,
    SendFrame,
    SendRecord,
    SessionEnding,
    StartTimer,
    Step,
    TimerFired,
)

SID = 0x3A7C51E2
CFG = SenderConfig(SID, responder=False, mtu=256, peer_max_record=4096, initial_credit=64)
TX = RecordSender(CFG)
PART = 256 - 13 - 7  # fragment bytes per full fragment


def frames(step: Step[SenderState]) -> list[Frame]:
    return [a.frame for a in step.actions if isinstance(a, SendFrame)]


def done(step: Step[SenderState]) -> list[RecordDone]:
    return [a for a in step.actions if isinstance(a, RecordDone)]


def ack(
    *entries: object, credit: int = 64, responder: bool = True, sid: int = SID
) -> FrameReceived:
    header = SessionHeader(FrameType.RECORD_ACK, sid, 5, responder, False)
    return FrameReceived(Frame(header, RecordAck(credit, entries)))  # type: ignore[arg-type]


def bitmap(*held: int, base: int = 0) -> bytes:
    out = bytearray(4)
    for i in held:
        out[(i - base) // 8] |= 1 << ((i - base) % 8)
    return bytes(out)


def send(data: bytes, state: SenderState | None = None, channel: int = 1) -> Step[SenderState]:
    return TX.step(state or TX.initial(), SendRecord(channel, data), 0)


def on_air(state: SenderState, fs: list[Frame], now: int = 0) -> Step[SenderState]:
    actions: list[object] = []
    for f in fs:
        step = TX.step(state, FrameSent(f), now)
        state, actions = step.state, [*actions, *step.actions]
    return Step(state, tuple(actions))  # type: ignore[arg-type]


# -------------------------------------------------------------- splitting


def test_single_when_it_fits_the_mtu_otherwise_full_fragments() -> None:
    assert TX.split(b"x" * (256 - 16)) == (b"x" * 240,)  # 13 + 3 + 240 = 256
    parts = TX.split(b"y" * (241 + PART))
    assert [len(p) for p in parts] == [PART, PART, 241 + PART - 2 * PART]
    assert b"".join(parts) == b"y" * (241 + PART)


def test_fragments_are_as_long_as_the_link_carries_best() -> None:
    # Decision 0137: shorter than the MTU, while a record that fits the MTU goes as one.
    narrow = RecordSender(replace(CFG, fragment_max=103))
    assert narrow.split(b"x" * 240) == (b"x" * 240,)
    parts = narrow.split(b"y" * 241)
    assert [len(p) for p in parts] == [PART - 153, PART - 153, 241 - 2 * (PART - 153)]
    assert b"".join(parts) == b"y" * 241


def test_a_new_record_is_numbered_and_polled() -> None:
    step = send(b"hello")
    (frame,) = frames(step)
    assert frame.header == SessionHeader(FrameType.RECORD_SINGLE, SID, 0, False, True)
    assert frame.body == RecordSingle(1, 0, b"hello")
    second = send(b"again", step.state)
    assert frames(second)[0].body == RecordSingle(1, 1, b"again")
    other = send(b"x", second.state, channel=2)
    assert frames(other)[0].body == RecordSingle(2, 0, b"x")  # IDs per channel


def test_fragments_poll_only_the_last_frame() -> None:
    fs = frames(send(b"z" * (2 * PART + 10)))
    assert [f.body.index for f in fs] == [0, 1, 2]  # type: ignore[union-attr]
    assert [f.header.poll for f in fs] == [False, False, True]  # type: ignore[union-attr]
    assert all(f.body.count == 3 for f in fs)  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "burst, polled", [(1, [3, 7, 9]), (3, [3, 7, 9]), (4, [3, 7, 9]), (8, [7, 9])]
)
def test_a_modem_with_few_frames_in_a_burst_is_not_polled_for_each(
    burst: int, polled: list[int]
) -> None:
    # Decision 0124: new parts, and the same ten sent again after an ACK timeout.
    tx = RecordSender(replace(CFG, frames_per_burst=burst))
    step = tx.step(tx.initial(), SendRecord(1, b"z" * (10 * PART)), 0)
    state, sent, waiting = step.state, [], frames(step)
    while waiting:
        assert len(waiting) <= max(burst, 4)
        f = waiting.pop(0)
        sent.append(f)
        step = tx.step(state, FrameSent(f), 0)
        state, waiting = step.state, waiting + frames(step)
    assert [f.body.index for f in sent if f.header.poll] == polled  # type: ignore[union-attr]
    again = frames(tx.step(state, TimerFired("ack:1:0", 6_000), 6_000))
    assert [f.body.index for f in again if f.header.poll] == polled  # type: ignore[union-attr]


def test_records_that_cannot_start_are_refused_locally() -> None:
    assert send(b"").actions == (RecordRefused(1, "size"),)
    assert send(b"x" * 4097).actions == (RecordRefused(1, "size"),)
    state = TX.initial()
    for _ in range(256):
        state = send(b"x", state).state
    assert send(b"x", state).actions == (RecordRefused(1, "outstanding"),)
    assert send(b"x", state, channel=2).actions != (RecordRefused(2, "outstanding"),)


# --------------------------------------------------------------- credit


def test_new_fragments_stay_within_the_credit() -> None:
    tight = RecordSender(replace(CFG, initial_credit=2))
    step = tight.step(tight.initial(), SendRecord(1, b"c" * (4 * PART)), 0)
    assert [f.body.index for f in frames(step)] == [0, 1]  # type: ignore[union-attr]
    assert step.state.credit == 0
    opened = tight.step(step.state, ack(AckPartial(1, 0, 0, bitmap(0, 1)), credit=5), 100)
    assert [f.body.index for f in frames(opened)] == [2, 3]  # type: ignore[union-attr]
    assert opened.state.credit == 3


# ----------------------------------------------------------- ACK waiting


def test_the_ack_wait_starts_when_the_polled_frame_is_on_the_air() -> None:
    step = send(b"z" * (2 * PART + 10))
    fs = frames(step)
    first = TX.step(step.state, FrameSent(fs[0]), 500)
    assert first.actions == ()  # not polled: no wait yet
    last = on_air(first.state, fs[1:], 2_000)
    assert last.actions == (StartTimer("ack:1:0", 8_000),)  # initial 6 s (A.4)


def test_partial_acks_accumulate_and_only_missing_fragments_are_resent() -> None:
    step = send(b"z" * (4 * PART))
    fs = frames(step)
    state = on_air(step.state, fs).state
    state = TX.step(state, ack(AckPartial(1, 0, 0, bitmap(0, 2))), 1_000).state
    state = TX.step(state, ack(AckPartial(1, 0, 0, bitmap(3))), 1_100).state
    resend = TX.step(state, TimerFired("ack:1:0", 7_000), 7_000)
    (again,) = frames(resend)
    assert again.body == fs[1].body and again.header.poll  # identical bytes (R04)
    assert resend.state.rtt.backoff == 1


def test_bits_beyond_the_count_or_for_a_single_record_are_ignored() -> None:
    step = send(b"z" * (2 * PART))
    state = on_air(step.state, frames(step)).state
    wild = TX.step(state, ack(AckPartial(1, 0, 0, bitmap(0, 5))), 10).state
    assert wild.records[(1, 0)].held == frozenset()
    single = send(b"s")
    s_state = on_air(single.state, frames(single)).state
    assert (
        TX.step(s_state, ack(AckPartial(1, 0, 0, bitmap(0))), 10).state.records[(1, 0)].held
        == frozenset()
    )


def test_received_stops_retransmission() -> None:
    step = send(b"z" * (2 * PART))
    state = on_air(step.state, frames(step)).state
    got = TX.step(state, ack(AckReceived(1, 0)), 900)
    assert CancelTimer("ack:1:0") in got.actions and got.state.records[(1, 0)].received
    assert frames(TX.step(got.state, TimerFired("ack:1:0", 9_000), 9_000)) == []


def test_accepted_and_rejected_end_the_record() -> None:
    step = send(b"hi")
    state = on_air(step.state, frames(step)).state
    ok = TX.step(state, ack(AckAccepted(1, 0)), 1_200)
    assert done(ok) == [RecordDone(1, 0, Outcome.ACCEPTED)] and ok.state.records == {}
    no = TX.step(state, ack(AckRejected(1, 0, 0x91)), 1_200)
    assert done(no) == [RecordDone(1, 0, Outcome.REJECTED, 0x91)]


def test_round_trips_are_measured_with_karns_rule() -> None:
    step = send(b"hi")
    state = on_air(step.state, frames(step), 1_000).state
    sampled = TX.step(state, ack(AckReceived(1, 0)), 3_000).state
    assert sampled.rtt == Rtt(2_000.0, 1_000.0, 0)
    assert sampled.rtt.timeout_ms() == 6_000  # 2 s + 4 x 1 s
    resent = TX.step(state, TimerFired("ack:1:0", 7_000), 7_000)
    late = on_air(resent.state, frames(resent), 7_100).state
    after = TX.step(late, ack(AckReceived(1, 0)), 9_000).state
    assert after.rtt.srtt is None  # ambiguous: not timed
    assert Rtt(None, 0.0, 6).timeout_ms() == 60_000 and Rtt().timed_out().backoff == 1


def test_acks_for_others_change_nothing() -> None:
    step = send(b"hi")
    state = on_air(step.state, frames(step)).state
    assert TX.step(state, ack(AckAccepted(1, 0), responder=False), 1) == Step(state)  # own DIR
    assert TX.step(state, ack(AckAccepted(1, 0), sid=1), 1) == Step(state)
    unknown = TX.step(state, ack(AckAccepted(9, 9)), 1)
    assert done(unknown) == [] and unknown.state.records == state.records
    probe = Frame(SessionHeader(FrameType.LINK_PROBE, SID, 1, True, True), LinkProbe(1, 0, 0))
    assert TX.step(state, FrameReceived(probe), 1) == Step(state)
    assert TX.step(state, FrameSent(probe), 1) == Step(state)
    assert TX.step(state, FrameNotSent(probe), 1) == Step(state)
    assert TX.step(state, TimerFired("ack:7:7", 1), 1) == Step(state)
    assert TX.step(state, FrameSent(), 1) == Step(state)


# ------------------------------------------------------------- failures


def test_a_frame_that_did_not_go_out_is_queued_again() -> None:
    step = send(b"hi")
    (frame,) = frames(step)
    again = TX.step(step.state, FrameNotSent(frame), 10)
    record = again.state.records[(1, 0)]
    assert frames(again) == [frame] and record.failures == (1,) and record.tries == (0,)


def test_retries_are_bounded_per_fragment() -> None:
    step = send(b"z" * (2 * PART))
    state = on_air(step.state, frames(step)).state
    for n in range(6):
        resend = TX.step(state, TimerFired("ack:1:0", n), n)
        assert len(frames(resend)) == 2
        state = on_air(resend.state, frames(resend), n).state
    final = TX.step(state, TimerFired("ack:1:0", 99), 99)
    assert done(final) == [RecordDone(1, 0, Outcome.DELIVERY_UNKNOWN)]


def test_never_on_the_air_ends_as_not_sent() -> None:
    step = send(b"hi")
    (frame,) = frames(step)
    state = step.state
    for _ in range(6):
        state = TX.step(state, FrameNotSent(frame), 1).state
    final = TX.step(state, FrameNotSent(frame), 2)
    assert done(final) == [RecordDone(1, 0, Outcome.NOT_SENT)]


def test_channel_closed_and_session_end() -> None:
    a = send(b"one")
    b = send(b"two", on_air(a.state, frames(a)).state, channel=2)
    gone = TX.step(b.state, ChannelGone(1), 5)  # record 1:0 went on the air (0072)
    assert done(gone) == [RecordDone(1, 0, Outcome.DELIVERY_UNKNOWN)]
    assert (2, 0) in gone.state.records
    other = TX.step(b.state, ChannelGone(2), 5)  # 2:0 handed out, outcome unknown
    assert done(other) == [RecordDone(2, 0, Outcome.DELIVERY_UNKNOWN)]
    ending = TX.step(b.state, SessionEnding(), 6)
    assert done(ending) == [
        RecordDone(1, 0, Outcome.DELIVERY_UNKNOWN),
        RecordDone(2, 0, Outcome.DELIVERY_UNKNOWN),  # handed out, outcome unknown (0072)
    ]


@pytest.mark.parametrize("entry", [AckReceived(1, 0), AckAccepted(1, 0)])
def test_timer_after_the_end_does_nothing(entry: object) -> None:
    step = send(b"hi")
    state = on_air(step.state, frames(step)).state
    after = TX.step(state, ack(entry), 1).state
    assert frames(TX.step(after, TimerFired("ack:1:0", 99), 99)) == []


def test_remaining_paths() -> None:
    # A second round-trip sample smooths (spec A.4).
    assert Rtt(2_000.0, 1_000.0, 0).sample(4_000) == Rtt(2_250.0, 1_250.0, 0)
    # Frames of records that already ended change nothing.
    step = send(b"hi")
    (frame,) = frames(step)
    ended = TX.step(on_air(step.state, [frame]).state, ack(AckAccepted(1, 0)), 1).state
    assert TX.step(ended, FrameSent(frame), 2) == Step(ended)
    assert TX.step(ended, FrameNotSent(frame), 2) == Step(ended)
    # A timeout while every missing fragment is still waiting in the queue sends nothing more.
    big = send(b"z" * (2 * PART))
    fs = frames(big)
    half = TX.step(big.state, FrameSent(fs[1]), 3).state  # fragment 0 still queued
    half = TX.step(half, ack(AckPartial(1, 0, 0, bitmap(1))), 4).state  # and 1 is held
    waiting = TX.step(half, TimerFired("ack:1:0", 9), 9)
    assert frames(waiting) == []


def test_local_failures_leave_the_delivery_budget_untouched() -> None:
    # Decision 0035: bursts that never went on the air have their own limit;
    # after five of them the record still gets its full six delivery retries.
    step = send(b"hi")
    (frame,) = frames(step)
    state = step.state
    for _ in range(5):
        state = TX.step(state, FrameNotSent(frame), 1).state
    state = on_air(state, [frame]).state
    assert state.records[(1, 0)].tries == (1,) and state.records[(1, 0)].failures == (5,)
    for n in range(6):
        resend = TX.step(state, TimerFired("ack:1:0", n), n)
        assert len(frames(resend)) == 1, n
        state = on_air(resend.state, frames(resend), n).state
    assert done(TX.step(state, TimerFired("ack:1:0", 99), 99)) == [
        RecordDone(1, 0, Outcome.DELIVERY_UNKNOWN)
    ]


def test_a_local_failure_does_not_make_the_round_trip_ambiguous() -> None:
    step = send(b"hi")
    (frame,) = frames(step)
    again = TX.step(step.state, FrameNotSent(frame), 1)
    assert not again.state.records[(1, 0)].retransmitted  # Karn: nothing went out twice


def test_after_received_the_sender_polls_for_the_final_status() -> None:
    # Spec 7.6: RECEIVED stops fragment retransmission; the sender waits for
    # ACCEPTED or REJECTED and polls with LINK_PROBE, at most `retries` times.
    from pyrsos.state import PollPeer

    step = send(b"hi")
    state = on_air(step.state, frames(step)).state
    got = TX.step(state, ack(AckReceived(1, 0)), 1_000)
    assert StartTimer("final:1:0", 1_000 + got.state.rtt.timeout_ms()) in got.actions
    assert TX.step(got.state, ack(AckReceived(1, 0)), 1_500).actions == ()  # already waiting
    state = got.state
    for n in range(6):
        poll = TX.step(state, TimerFired("final:1:0", 10_000 * (n + 1)), 10_000 * (n + 1))
        assert any(isinstance(a, PollPeer) for a in poll.actions) and frames(poll) == []
        state = poll.state
    assert state.records[(1, 0)].polls == 6
    final = TX.step(state, TimerFired("final:1:0", 99_000), 99_000)
    assert done(final) == [RecordDone(1, 0, Outcome.DELIVERY_UNKNOWN)]
    answered = TX.step(got.state, ack(AckAccepted(1, 0)), 2_000)
    assert CancelTimer("final:1:0") in answered.actions
    assert TX.step(answered.state, TimerFired("final:1:0", 3_000), 3_000) == Step(answered.state)
    assert TX.step(state, TimerFired("final:9:9", 1), 1) == Step(state)


def drain_all(step: Step[SenderState]) -> list[Frame]:
    """Every frame the sender hands out while each goes on the air in turn."""
    out, state, pending = [], step.state, frames(step)
    while pending:
        frame = pending.pop(0)
        out.append(frame)
        after = TX.step(state, FrameSent(frame), 0)
        state = after.state
        pending += frames(after)
    return out


def test_new_parts_go_out_one_burst_at_a_time() -> None:
    step = send(b"z" * (10 * PART))
    assert len(frames(step)) == 8  # one burst queued, the rest follows (decision 0040)
    fs = drain_all(step)
    assert [f.body.index for f in fs] == list(range(10))  # type: ignore[union-attr]


def test_poll_every_eighth_frame_and_on_the_last() -> None:
    fs = drain_all(send(b"z" * (10 * PART)))
    assert [i for i, f in enumerate(fs) if f.header.poll] == [7, 9]  # type: ignore[union-attr]


def test_invariant_every_record_starts_its_own_ack_wait() -> None:
    """Invariant (decision 0039): each outstanding record starts its ACK wait when
    its own last part of a round is on the air, whichever frame carries POLL."""
    tight = RecordSender(replace(CFG, initial_credit=0))
    state = tight.step(tight.initial(), SendRecord(1, b"first"), 0).state
    state = tight.step(state, SendRecord(1, b"second"), 0).state
    opened = tight.step(state, ack(credit=10), 0)  # credit opens: both go in one round
    fs = frames(opened)
    assert len(fs) == 2  # both in one round
    first = tight.step(opened.state, FrameSent(fs[0]), 100)
    assert first.actions == (StartTimer("ack:1:0", 6_100),)
    second = tight.step(first.state, FrameSent(fs[1]), 200)
    assert second.actions == (StartTimer("ack:1:1", 6_200),)


# ------------------------------------------------------------ credit (T4.5)


def reply(credit: int, seq: int) -> FrameReceived:
    from pyrsos.codec.frames import LinkProbeReply

    header = SessionHeader(FrameType.LINK_PROBE_REPLY, SID, seq, True, False)
    return FrameReceived(Frame(header, LinkProbeReply(1, 0, 0, None, credit)))


def ack_seq(seq: int, credit: int, *entries: object) -> FrameReceived:
    header = SessionHeader(FrameType.RECORD_ACK, SID, seq, True, False)
    return FrameReceived(Frame(header, RecordAck(credit, entries)))  # type: ignore[arg-type]


def test_credit_comes_from_the_newest_frame_and_ack_entries_always_merge() -> None:
    # Decision 0040: an older advertisement arriving late never overwrites a newer
    # one, while its ACK entries are still taken.
    step = send(b"z" * (4 * PART))
    state = on_air(step.state, frames(step)).state
    newer = TX.step(state, ack_seq(20, 7, AckPartial(1, 0, 0, bitmap(0))), 1).state
    older = TX.step(newer, ack_seq(19, 99, AckPartial(1, 0, 0, bitmap(2))), 2).state
    assert older.credit == 7 and older.credit_seq == 20
    assert older.records[(1, 0)].held == frozenset({0, 2})
    probed = TX.step(older, reply(30, 21), 3).state  # a LINK_PROBE_REPLY counts too
    assert probed.credit == 30 and probed.credit_seq == 21
    across_wrap = TX.step(replace(probed, credit_seq=65535), reply(5, 0), 4).state
    assert across_wrap.credit == 5


def test_credit_zero_stops_new_data_and_probes_until_it_reopens() -> None:
    from pyrsos.state import PollPeer

    closed = RecordSender(replace(CFG, initial_credit=0))
    step = closed.step(closed.initial(), SendRecord(1, b"waiting"), 0)
    assert frames(step) == [] and step.actions == (StartTimer("credit", 6_000),)
    poll = closed.step(step.state, TimerFired("credit", 6_000), 6_000)
    assert any(isinstance(a, PollPeer) for a in poll.actions)
    assert StartTimer("credit", 6_000 + 24_000) in poll.actions  # doubling waits
    opened = closed.step(poll.state, reply(3, 1), 7_000)
    assert [f.body for f in frames(opened)] == [RecordSingle(1, 0, b"waiting")]
    assert opened.state.credit_polls == 0
    idle = closed.step(opened.state, TimerFired("credit", 9_000), 9_000)
    assert idle.actions == ()  # nothing waits for credit any more
    other = Frame(
        SessionHeader(FrameType.LINK_PROBE_REPLY, 1, 1, True, False), reply(9, 2).frame.body
    )
    assert closed.step(step.state, FrameReceived(other), 1).state == step.state
    own = Frame(
        SessionHeader(FrameType.LINK_PROBE_REPLY, SID, 1, False, False), reply(9, 2).frame.body
    )
    assert closed.step(step.state, FrameReceived(own), 1).state == step.state


# ------------------------------------------------- cancel and expiry (T4.6)


def cancel_frames(step: Step[SenderState]) -> list[object]:
    return [f.body for f in frames(step) if f.header.type == FrameType.RECORD_CANCEL]


def test_cancel_before_anything_was_sent_ends_the_record_here() -> None:
    from pyrsos.state import CancelRecord

    closed = RecordSender(replace(CFG, initial_credit=0))
    waiting = closed.step(closed.initial(), SendRecord(1, b"never"), 0).state
    step = closed.step(waiting, CancelRecord(1, 0), 10)
    assert done(step) == [RecordDone(1, 0, Outcome.NOT_SENT)] and frames(step) == []


def test_cancel_after_sending_waits_for_the_answer_and_retries() -> None:
    from pyrsos.codec.frames import RecordCancel
    from pyrsos.state import CancelRecord

    step = send(b"z" * (3 * PART))
    state = on_air(step.state, frames(step)).state
    cancel = TX.step(state, CancelRecord(1, 0), 1_000)
    assert cancel_frames(cancel) == [RecordCancel(1, 0)]
    (frame,) = frames(cancel)
    assert frame.header.poll and CancelTimer("ack:1:0") in cancel.actions  # type: ignore[union-attr]
    cancelling = cancel.state
    assert TX.step(cancelling, CancelRecord(1, 0), 1_001).actions == ()  # already cancelling
    # Only ACCEPTED or REJECTED answers it; PARTIAL and RECEIVED change nothing.
    after = TX.step(cancelling, ack(AckReceived(1, 0)), 1_100).state.records[(1, 0)]
    assert after.cancelling and not after.received
    assert frames(TX.step(cancelling, TimerFired("ack:1:0", 9_000), 9_000)) == []
    assert frames(TX.step(cancelling, TimerFired("final:1:0", 9_000), 9_000)) == []
    no = TX.step(cancelling, ack(AckRejected(1, 0, 0x05)), 1_200)
    assert done(no) == [RecordDone(1, 0, Outcome.REJECTED, 0x05)]
    yes = TX.step(cancelling, ack(AckAccepted(1, 0)), 1_200)  # the application had it already
    assert done(yes) == [RecordDone(1, 0, Outcome.ACCEPTED)]
    for n in range(6):  # unanswered: RECORD_CANCEL again, at doubling waits
        again = TX.step(cancelling, TimerFired("cancel:1:0", 2_000 + n), 2_000 + n)
        assert cancel_frames(again) == [RecordCancel(1, 0)]
        cancelling = again.state
    final = TX.step(cancelling, TimerFired("cancel:1:0", 99_000), 99_000)
    assert done(final) == [RecordDone(1, 0, Outcome.DELIVERY_UNKNOWN)]
    assert TX.step(final.state, TimerFired("cancel:1:0", 99_001), 99_001).actions == ()
    assert TX.step(state, TimerFired("cancel:1:0", 1), 1).actions == ()  # not cancelling


def test_expiry_cancels_the_record() -> None:
    from pyrsos.codec.frames import RecordCancel

    step = TX.step(TX.initial(), SendRecord(1, b"soon stale", expires_at_ms=60_000), 0)
    assert StartTimer("expire:1:0", 60_000) in step.actions
    state = on_air(step.state, frames(step)).state
    expired = TX.step(state, TimerFired("expire:1:0", 60_000), 60_000)
    assert cancel_frames(expired) == [RecordCancel(1, 0)]
    gone = TX.step(TX.initial(), TimerFired("expire:1:0", 1), 1)
    assert gone.actions == ()


def test_a_close_racing_an_ack_ends_the_record_exactly_once() -> None:
    # The channel closes while the ACCEPTED is on its way: the record ends once,
    # DELIVERY_UNKNOWN because it went on the air and the receiver may have
    # accepted it (decision 0072, refining 0041), and the late ACK finds nothing.
    step = send(b"hi")
    state = on_air(step.state, frames(step)).state
    closed = TX.step(state, ChannelGone(1), 500)
    late = TX.step(closed.state, ack(AckAccepted(1, 0)), 600)
    assert done(closed) == [RecordDone(1, 0, Outcome.DELIVERY_UNKNOWN)] and done(late) == []
    # Handed to the modem, outcome not known when the channel closes: unknown.
    with_modem = TX.step(send(b"hi").state, ChannelGone(1), 500)
    assert done(with_modem) == [RecordDone(1, 0, Outcome.DELIVERY_UNKNOWN)]
    # Nothing handed out yet (no credit): it never left.
    starved = RecordSender(SenderConfig(SID, False, 256, 4096, initial_credit=0))
    waiting = starved.step(starved.initial(), SendRecord(1, b"hi"), 400).state
    assert not waiting.records[(1, 0)].may_have_left
    never = starved.step(waiting, ChannelGone(1), 500)
    assert done(never) == [RecordDone(1, 0, Outcome.REJECTED, 0x03)]
    acked = TX.step(state, ack(AckAccepted(1, 0)), 500)
    then_closed = TX.step(acked.state, ChannelGone(1), 600)
    assert done(acked) == [RecordDone(1, 0, Outcome.ACCEPTED)] and done(then_closed) == []


def test_cancel_withdraws_the_records_queued_frames_first() -> None:
    from pyrsos.state import CancelRecord, WithdrawQueued

    step = send(b"z" * (3 * PART))
    fs = frames(step)
    state = TX.step(step.state, FrameSent(fs[0]), 0).state  # 1 and 2 still queued
    cancel = TX.step(state, CancelRecord(1, 0), 100)
    kinds = [type(a).__name__ for a in cancel.actions if not isinstance(a, CancelTimer)]
    assert kinds[:2] == ["WithdrawQueued", "Resend"]  # before the RECORD_CANCEL
    assert WithdrawQueued(1, 0) in cancel.actions
    assert cancel.state.records[(1, 0)].queued == frozenset()


def test_the_ack_wait_starts_when_nothing_of_the_record_is_queued() -> None:
    # Decision 0045: in whatever order the parts go out, and also when the last
    # one still queued turns out not to be needed.
    step = send(b"z" * (3 * PART))
    f0, f1, f2 = frames(step)
    state = TX.step(step.state, FrameSent(f2), 10).state  # out of order
    state = TX.step(state, FrameSent(f0), 20).state
    last = TX.step(state, FrameSent(f1), 30)
    assert StartTimer("ack:1:0", 30 + 6_000) in last.actions
    # A part held by the peer and dropped from the queue completes the round too.
    state = TX.step(step.state, FrameSent(f0), 10).state
    state = TX.step(state, FrameSent(f1), 20).state
    state = TX.step(state, ack(AckPartial(1, 0, 0, bitmap(2))), 25).state  # 2 held already
    dropped = TX.step(state, FrameNotSent(f2), 30)
    assert dropped.actions == (StartTimer("ack:1:0", 30 + dropped.state.rtt.timeout_ms()),)
    assert dropped.state.records[(1, 0)].queued == frozenset()
    got = TX.step(state, ack(AckReceived(1, 0)), 26).state
    assert TX.step(got, FrameNotSent(f2), 30).actions == ()  # RECEIVED: nothing to wait for


def test_a_fragment_not_sent_during_a_cancel_is_let_go() -> None:
    # Decision 0071: a fragment that was with the modem when the record was
    # cancelled, and then reported not sent, is not queued again: spec 7.6 says a
    # record being cancelled sends no more fragments, and repeated failures must
    # not end the record before the cancel's answer does.
    from pyrsos.state import CancelRecord
    from pyrsos.state.session import FrameNotSent

    step = send(b"z" * (3 * PART))
    sent = frames(step)
    state = on_air(step.state, sent[:2]).state  # the third is still with the modem
    cancelling = TX.step(state, CancelRecord(1, 0), 1_000).state
    for n in range(10):  # however often it comes back unsent
        after = TX.step(cancelling, FrameNotSent(sent[2]), 1_100 + n)
        assert frames(after) == [] and done(after) == []
        cancelling = after.state
    record = cancelling.records[(1, 0)]
    assert record.cancelling and not record.queued


# ---------------------------------------------------------- decision 0072


def test_a_finished_record_leaves_nothing_queued() -> None:
    # Whatever ends a record (final ACK, local failures), every frame of it still
    # waiting for the channel is withdrawn; other records keep theirs.
    from pyrsos.state import WithdrawQueued
    from pyrsos.state.session import FrameNotSent

    step = send(b"z" * (3 * PART))
    fs = frames(step)
    state = TX.step(step.state, FrameSent(fs[0]), 0).state  # 1 and 2 still queued
    accepted = TX.step(state, ack(AckAccepted(1, 0)), 100)
    assert WithdrawQueued(1, 0) in accepted.actions
    assert done(accepted) == [RecordDone(1, 0, Outcome.ACCEPTED)]
    failing = state
    for n in range(20):  # fragment 1 never goes on the air, until the record gives up
        step_n = TX.step(failing, FrameNotSent(fs[1]), 200 + n)
        failing = step_n.state
        if done(step_n):
            assert WithdrawQueued(1, 0) in step_n.actions  # fragment 2 is withdrawn too
            break
    else:
        raise AssertionError("the record never ended")


def test_a_record_past_its_deadline_is_refused_before_numbering() -> None:
    from pyrsos.state import RecordRefused, SendRecord

    for expiry in (999, 1_000):  # in the past, and exactly now
        step = TX.step(TX.initial(), SendRecord(1, b"late", expires_at_ms=expiry), 1_000)
        assert step.actions == (RecordRefused(1, "expired"),)
        assert not step.state.records and 1 not in step.state.next_id
    fine = TX.step(TX.initial(), SendRecord(1, b"ok", expires_at_ms=1_001), 1_000)
    assert frames(fine)


def test_an_outage_spends_no_retries_and_resumes_where_it_was() -> None:
    # Spec 8.3: while the link is recovering, the delivery timers stop; expiry does
    # not. On resume each timer starts afresh with the tries already spent.
    from pyrsos.state import LinkPaused, LinkResumed

    step = TX.step(TX.initial(), SendRecord(1, b"z" * (2 * PART), expires_at_ms=500_000), 0)
    state = on_air(step.state, frames(step)).state
    tries_before = state.records[(1, 0)].tries
    paused = TX.step(state, LinkPaused(), 1_000)
    assert CancelTimer("ack:1:0") in paused.actions and paused.state.paused
    assert CancelTimer("expire:1:0") not in paused.actions
    quiet = paused.state
    for t in range(2_000, 180_000, 5_000):  # many ACK timeouts' worth of outage
        later = TX.step(quiet, TimerFired("ack:1:0", t), t)
        assert later.actions == () and frames(later) == []
        quiet = later.state
    assert quiet.records[(1, 0)].tries == tries_before  # nothing spent
    resumed = TX.step(quiet, LinkResumed(), 180_000)
    assert not resumed.state.paused
    assert any(isinstance(a, StartTimer) and a.name == "ack:1:0" for a in resumed.actions)
    expired = TX.step(quiet, TimerFired("expire:1:0", 500_000), 500_000)
    assert frames(expired) or done(expired)  # the application's deadline still applies


def test_a_new_channel_lifetime_numbers_its_records_from_zero() -> None:
    # Spec 7.2, decision 0074: record IDs start at 0 on every channel; a number
    # used again after its close starts again at 0.
    state = send(b"a").state
    state = TX.step(state, SendRecord(1, b"b"), 0).state
    assert state.next_id[1] == 2
    gone = TX.step(state, ChannelGone(1), 10).state
    again = TX.step(gone, SendRecord(1, b"c"), 20)
    assert frames(again)[0].body.record_id == 0  # type: ignore[union-attr]


def test_parts_the_runtime_took_back_never_left() -> None:
    # Decision 0074: told which parts were withdrawn from the queue, the sender
    # knows exactly whether anything of the record may have reached the receiver.
    step = send(b"z" * (3 * PART))
    state = TX.step(step.state, FrameSent(frames(step)[0]), 0).state  # 0 on the air
    all_back = TX.step(send(b"hi").state, ChannelGone(1, frozenset({(0, 0)})), 5)
    assert done(all_back) == [RecordDone(1, 0, Outcome.REJECTED, 0x03)]
    some_left = TX.step(state, ChannelGone(1, frozenset({(0, 1), (0, 2)})), 5)
    assert done(some_left) == [RecordDone(1, 0, Outcome.DELIVERY_UNKNOWN)]
    with_modem = TX.step(send(b"hi").state, ChannelGone(1, frozenset()), 5)
    assert done(with_modem) == [RecordDone(1, 0, Outcome.DELIVERY_UNKNOWN)]


def test_the_answer_to_a_cancel_is_no_round_trip_sample() -> None:
    from pyrsos.state import CancelRecord

    step = send(b"hi")
    state = on_air(step.state, frames(step), 1_000).state  # polled at 1 s
    cancelled = TX.step(state, CancelRecord(1, 0), 50_000).state  # no ACK yet
    answered = TX.step(cancelled, ack(AckAccepted(1, 0)), 52_000).state
    assert answered.rtt.srtt is None  # 51 s from the data to the cancel's answer is not an RTT


# ------------------------------------------------------------ packed records


def test_a_record_goes_packed_only_where_that_helps_and_is_taken() -> None:
    packs = RecordSender(replace(CFG, packs=True))
    long, short = b"power out, water on. " * 40, b"73"

    def sent(machine: RecordSender, data: bytes) -> list[Frame]:
        return frames(machine.step(machine.initial(), SendRecord(1, data), 0))

    (one,) = sent(packs, long)  # the whole record fits in one frame now
    assert isinstance(one.header, SessionHeader) and one.header.packed
    assert isinstance(one.body, RecordSingle) and unpacked(one.body.record, 4_096) == long
    (plain,) = sent(packs, short)
    assert isinstance(plain.header, SessionHeader) and not plain.header.packed
    assert isinstance(plain.body, RecordSingle) and plain.body.record == short
    assert len(sent(TX, long)) == 4  # a station that does not take them
    assert all(isinstance(f.header, SessionHeader) and not f.header.packed for f in sent(TX, long))


def test_what_is_sent_again_says_that_it_is_packed_too() -> None:
    packs = RecordSender(replace(CFG, packs=True))
    data = random.Random(3).randbytes(700) + bytes(400)
    step = packs.step(packs.initial(), SendRecord(1, data), 0)
    first = frames(step)
    assert len(first) > 1
    state = step.state
    for f in first:
        state = packs.step(state, FrameSent(f), 0).state
    again = frames(packs.step(state, TimerFired("ack:1:0", 60_000), 60_000))
    assert len(again) == len(first)
    assert all(isinstance(f.header, SessionHeader) and f.header.packed for f in again)


def test_the_longest_record_is_measured_before_it_is_packed() -> None:
    packs = RecordSender(replace(CFG, packs=True))
    step = packs.step(packs.initial(), SendRecord(1, bytes(4_097)), 0)
    assert step.actions == (RecordRefused(1, "size"),)
