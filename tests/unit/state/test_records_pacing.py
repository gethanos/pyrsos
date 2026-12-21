# SPDX-License-Identifier: AGPL-3.0-or-later
"""Record sender pacing on a shared channel: decision 0107."""

from dataclasses import replace

import pytest

from pyrsos.codec import Frame, SessionHeader
from pyrsos.codec.frames import AckAccepted, AckPartial, AckReceived, RecordAck
from pyrsos.codec.registry import FrameType
from pyrsos.state import (
    ChannelShared,
    FrameReceived,
    FrameSent,
    LinkPaused,
    RecordSender,
    Resend,
    SenderConfig,
    SenderState,
    SendFrame,
    SendRecord,
    StartBackoff,
    StartTimer,
    Step,
    TimerFired,
)

SID = 0x3A7C51E2
CFG = SenderConfig(SID, responder=False, mtu=256, peer_max_record=4096, initial_credit=64)
TX = RecordSender(CFG)
PART = 256 - 13 - 7  # fragment bytes per full fragment


def frames(step: Step[SenderState]) -> list[Frame]:
    return [a.frame for a in step.actions if isinstance(a, SendFrame | Resend)]


def ack(*entries: object) -> FrameReceived:
    header = SessionHeader(FrameType.RECORD_ACK, SID, 5, True, False)
    return FrameReceived(Frame(header, RecordAck(64, entries)))  # type: ignore[arg-type]


def bitmap(*held: int) -> bytes:
    out = bytearray(4)
    for i in held:
        out[i // 8] |= 1 << (i % 8)
    return bytes(out)


def on_air(tx: RecordSender, state: SenderState, fs: list[Frame], now: int) -> Step[SenderState]:
    actions: list[object] = []
    for f in fs:
        step = tx.step(state, FrameSent(f), now)
        state, actions = step.state, [*actions, *step.actions]
    return Step(state, tuple(actions))  # type: ignore[arg-type]


def sent(records: list[bytes], tx: RecordSender = TX, shared: bool = False) -> Step[SenderState]:
    """Records handed to the sender, every frame it hands out put on the air at 0."""
    state = tx.step(tx.initial(), ChannelShared(shared), 0).state
    out: list[object] = []
    for data in records:
        step = tx.step(state, SendRecord(1, data), 0)
        state, out = step.state, [*out, *step.actions]
        pending = frames(step)
        while pending:
            air = tx.step(state, FrameSent(pending.pop(0)), 0)
            state, out = air.state, [*out, *air.actions]
            pending += frames(air)
    return Step(state, tuple(out))  # type: ignore[arg-type]


def timeout(
    state: SenderState, record_id: int, now: int, tx: RecordSender = TX
) -> Step[SenderState]:
    return tx.step(state, TimerFired(f"ack:1:{record_id}", now), now)


# ------------------------------------------------------------ loss estimate


def test_a_timeout_the_sender_acts_on_raises_the_loss_estimate() -> None:
    state = sent([b"a"]).state
    once = timeout(state, 0, 7_000)
    assert once.state.loss == 0.25 and frames(once)
    twice = timeout(on_air(TX, once.state, frames(once), 7_100).state, 0, 20_000)
    assert twice.state.loss == pytest.approx(0.4375)


def test_timers_the_sender_ignores_leave_the_estimate_alone() -> None:
    state = sent([b"a"]).state
    assert timeout(state, 9, 7_000).state.loss == 0  # no such record
    received = TX.step(state, ack(AckReceived(1, 0)), 900).state
    assert timeout(received, 0, 7_000).state.loss == 0  # already RECEIVED
    paused = TX.step(state, LinkPaused(), 1_000).state
    assert timeout(paused, 0, 7_000).state.loss == 0  # the session recovers


def test_only_the_first_entry_answering_a_round_lowers_the_estimate() -> None:
    state = replace(sent([b"z" * (3 * PART)]).state, loss=0.5)
    first = TX.step(state, ack(AckPartial(1, 0, 0, bitmap(0))), 1_000).state
    assert first.loss == 0.375
    again = TX.step(first, ack(AckPartial(1, 0, 0, bitmap(1))), 1_100).state
    assert again.loss == 0.375  # the same round, answered already
    duplicate = TX.step(first, ack(AckPartial(1, 0, 0, bitmap(0))), 1_200).state
    assert duplicate.loss == 0.375


def test_one_ack_answering_three_records_answers_three_rounds() -> None:
    state = replace(sent([b"a", b"b", b"c"]).state, loss=0.5)
    after = TX.step(state, ack(AckAccepted(1, 0), AckAccepted(1, 1), AckAccepted(1, 2)), 1_000)
    assert after.state.loss == pytest.approx(0.5 * 0.75**3)
    gone = TX.step(after.state, ack(AckAccepted(1, 0)), 1_100).state
    assert gone.loss == after.state.loss  # no longer outstanding


# --------------------------------------------------------- a lone station


def test_off_a_shared_channel_nothing_changes_however_much_is_lost() -> None:
    step = sent([b"a"])
    state = step.state
    for n in range(5):
        resend = timeout(state, 0, 10_000 * (n + 1))
        air = on_air(TX, resend.state, frames(resend), 10_000 * (n + 1) + 100)
        assert all(not isinstance(a, StartBackoff) for a in air.actions)
        state = air.state
    assert state.loss > 0.4 and state.window is None and state.room() is None


def test_a_lone_station_streams_within_credit_as_before() -> None:
    step = sent([b"z" * (15 * PART), b"y" * (15 * PART)])
    assert step.state.in_flight() == 30  # 30 parts out without an ACK: credit is the limit


# ----------------------------------------------------- the congestion window


def shared_after_two_losses(parts: int, records: int = 1) -> Step[SenderState]:
    """Record 0 of ``parts`` parts times out twice on a shared channel; any further
    records (one part each) went out with it and are still waiting."""
    state = sent([b"z" * (parts * PART)] + [b"w"] * (records - 1), shared=True).state
    first = timeout(state, 0, 7_000)
    state = on_air(TX, first.state, frames(first), 7_100).state
    assert state.window is None  # one timeout is not sustained loss
    return timeout(state, 0, 30_000)


def test_sustained_loss_on_a_shared_channel_opens_the_window() -> None:
    state = shared_after_two_losses(10).state
    assert state.window == 5.0 and state.decreased_ms == 30_000  # floor(10 / 2)


def test_no_window_without_a_shared_channel_or_without_sustained_loss() -> None:
    lone = sent([b"z" * (10 * PART)]).state
    for now in (7_000, 30_000, 60_000):
        resend = timeout(lone, 0, now)
        lone = on_air(TX, resend.state, frames(resend), now + 100).state
    assert lone.loss >= 0.4 and lone.window is None  # sustained loss, but heard no one
    once = timeout(sent([b"z" * (10 * PART)], shared=True).state, 0, 7_000).state
    assert once.window is None  # shared, but one timeout is not sustained loss


def test_the_window_shrinks_once_per_episode() -> None:
    step = shared_after_two_losses(10, records=2)
    assert step.state.window == 5.0
    # Record 1 went out with the first round, before the decrease: same episode.
    same = timeout(step.state, 1, 31_000)
    assert same.state.window == 5.0 and frames(same)
    # Record 0's resend goes on the air after the decrease: its timeout is a new one.
    later = on_air(TX, same.state, frames(step), 40_000).state
    halved = timeout(later, 0, 60_000).state
    assert halved.window == 2.0 and halved.decreased_ms == 60_000  # floor(min(5, 11) / 2)


def test_new_parts_wait_for_the_window_and_retransmissions_do_not() -> None:
    step = shared_after_two_losses(10)
    assert step.state.window == 5.0
    assert len(frames(step)) == 10  # the timeout that set the window still resent all 10
    queued = TX.step(step.state, SendRecord(1, b"new"), 31_000)
    assert frames(queued) == []  # 10 in flight, window 5: the new record waits


def test_answered_rounds_grow_the_window_and_lift_it_at_the_initial_credit() -> None:
    tx = RecordSender(replace(CFG, initial_credit=3))
    state = sent([b"a", b"b", b"c"], tx, shared=True).state
    state = replace(state, window=2.0, decreased_ms=0, loss=0.5)
    grown = tx.step(state, ack(AckAccepted(1, 0)), 1_000).state
    assert grown.window == 2.5
    more = tx.step(grown, ack(AckAccepted(1, 1)), 1_100).state
    assert more.window == pytest.approx(2.9)
    lifted = tx.step(more, ack(AckAccepted(1, 2)), 1_200).state
    assert lifted.window is None  # 2.9 + 1/2.9 reaches the peer's initial credit of 3


def test_a_window_below_the_count_cancels_nothing() -> None:
    step = shared_after_two_losses(10)
    assert step.state.in_flight() == 10 and step.state.room() == 0
    assert step.state.records[(1, 0)].started == frozenset(range(10))
    assert not [a for a in step.actions if type(a).__name__ == "WithdrawQueued"]


# --------------------------------------------------------- the in-flight count


def test_the_in_flight_count_is_derived_from_the_records() -> None:
    state = sent([b"z" * (4 * PART)]).state
    assert state.in_flight() == 4
    held = TX.step(state, ack(AckPartial(1, 0, 0, bitmap(1))), 1_000).state
    assert held.in_flight() == 3  # a held part leaves once
    again = TX.step(held, ack(AckPartial(1, 0, 0, bitmap(1))), 1_100).state
    assert again.in_flight() == 3  # a repeated hold removes nothing more
    resend = timeout(again, 0, 7_000)
    assert resend.state.in_flight() == 3  # a resent part is the same part
    received = TX.step(resend.state, ack(AckReceived(1, 0)), 8_000).state
    assert received.in_flight() == 0  # RECEIVED removes all its parts
    ended = TX.step(state, ack(AckAccepted(1, 0)), 1_000).state
    assert ended.in_flight() == 0  # so does the end of the record


# ----------------------------------------------------------- the resend wait


def test_on_a_shared_channel_the_ack_wait_is_stretched_by_the_estimate() -> None:
    state = replace(sent([b"a"], shared=True).state, loss=0.5)
    resend = timeout(state, 0, 7_000)
    loss = resend.state.loss
    air = on_air(TX, resend.state, frames(resend), 7_100)
    (wait,) = [a for a in air.actions if isinstance(a, StartBackoff | StartTimer)]
    base = resend.state.rtt.timeout_ms()
    assert wait == StartBackoff("ack:1:0", base, int(3 * loss * base))


def test_off_a_shared_channel_the_ack_wait_is_the_a4_wait() -> None:
    state = replace(sent([b"a"]).state, loss=0.5)
    resend = timeout(state, 0, 7_000)
    air = on_air(TX, resend.state, frames(resend), 7_100)
    assert StartTimer("ack:1:0", 7_100 + resend.state.rtt.timeout_ms()) in air.actions


# ------------------------------------------------------------ pause and resume


def test_a_delivery_wait_restarted_after_a_pause_is_paced_like_any_other() -> None:
    from pyrsos.state import LinkResumed

    state = replace(sent([b"a"], shared=True).state, loss=0.5)
    paused = TX.step(state, LinkPaused(), 1_000).state
    resumed = TX.step(paused, LinkResumed(), 50_000)
    base = resumed.state.rtt.timeout_ms()
    assert StartBackoff("ack:1:0", base, int(3 * 0.5 * base)) in resumed.actions
    assert resumed.state.records[(1, 0)].round_ms == 50_000  # its wait starts now
    lone = TX.step(
        TX.step(replace(sent([b"a"]).state, loss=0.5), LinkPaused(), 1_000).state,
        LinkResumed(),
        50_000,
    )
    assert StartTimer("ack:1:0", 50_000 + base) in lone.actions  # off a shared channel: as before


def test_a_record_that_ends_without_an_ack_lets_the_waiting_one_start() -> None:
    state = sent([b"z" * (4 * PART)], shared=True).state
    state = replace(state, window=1.0, decreased_ms=0, loss=0.5)
    state = TX.step(state, SendRecord(1, b"next"), 0).state  # waits behind the window
    assert [r.record_id for r in state.records.values() if r.started] == [0]
    now = 0
    while (1, 0) in state.records:  # record 0 times out until its tries are spent
        now += 300_000
        step = timeout(state, 0, now)
        state = on_air(TX, step.state, frames(step), now + 100).state
    assert state.records[(1, 1)].started  # the waiting record went out


# ------------------------------------------------------------ cancel, channel, credit


def test_a_cancelled_record_answers_no_round_and_counts_only_what_went_out() -> None:
    from pyrsos.state import CancelRecord

    step = TX.step(sent([], shared=True).state, SendRecord(1, b"z" * (4 * PART)), 0)
    first, *rest = frames(step)
    state = TX.step(step.state, FrameSent(first), 0).state  # one part on the air, three queued
    state = replace(state, loss=0.5)
    cancelled = TX.step(state, CancelRecord(1, 0), 1_000).state
    assert cancelled.in_flight() == 1  # the parts that never went out are not in flight
    answered = TX.step(cancelled, ack(AckAccepted(1, 0)), 2_000).state
    assert answered.loss == 0.5  # the delivery wait had ended: no round was answered


def test_a_closed_channel_frees_the_window_for_the_next_record() -> None:
    from pyrsos.state import ChannelGone

    state = sent([b"z" * (4 * PART)], shared=True).state
    state = replace(state, window=1.0, decreased_ms=0, loss=0.5)
    state = TX.step(state, SendRecord(2, b"other channel"), 0).state
    assert not state.records[(2, 0)].started
    after = TX.step(state, ChannelGone(1, frozenset()), 1_000)
    assert after.state.records[(2, 0)].started  # channel 1's record ended, room opened


def test_credit_still_limits_new_parts_when_the_window_allows_them() -> None:
    from pyrsos.state import FrameReceived as Received

    state = sent([b"a"], shared=True).state
    state = replace(state, window=8.0, decreased_ms=0)
    header = SessionHeader(FrameType.RECORD_ACK, SID, 9, True, False)
    no_credit = TX.step(state, Received(Frame(header, RecordAck(0, ()))), 1_000).state
    blocked = TX.step(no_credit, SendRecord(1, b"b"), 1_100)
    assert frames(blocked) == []  # room in the window, but no credit
