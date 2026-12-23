# SPDX-License-Identifier: AGPL-3.0-or-later
"""The rate control of Pyrsos-DATAC on its own (profile section 6; decision 0116)."""

import random

import pytest

from pyrsos.adapters.datac.block import RateCode, RateItem
from pyrsos.adapters.datac.rate import (
    CONFIRMS,
    FIRST_HURDLE,
    LAST_HURDLE,
    MOST_SESSIONS,
    PROVEN_AFTER,
    TRIES,
    UNANSWERED,
    UP_DB,
    RateControl,
)

S = 0x3A7C51E2
GOOD, WEAK = UP_DB + 3, UP_DB - 1


def hear(rate: RateControl, mode: int, blocks: int, snr_db: float = GOOD) -> None:
    for _ in range(blocks):
        rate.data(S, mode, snr_db)


def ask(transaction: int, mode: int) -> RateItem:
    return RateItem(RateCode.REQUEST, S, transaction, 1 - mode, mode)


def confirm(transaction: int) -> RateItem:
    return RateItem(RateCode.CONFIRM, S, transaction, 0, 1)


# --------------------------------------------------------------- the receiver


def test_the_receiver_asks_for_the_fast_mode_after_enough_good_blocks() -> None:
    rate = RateControl()
    hear(rate, 0, FIRST_HURDLE - 1)
    assert rate.take_items(S) == ()
    hear(rate, 0, 1)
    assert rate.take_items(S) == (RateItem(RateCode.REQUEST, S, 1, 0, 1),)


def test_one_faded_block_does_not_count_against_the_average_but_a_weak_link_does() -> None:
    faded, weak = RateControl(), RateControl()
    for snr_db in (GOOD, UP_DB - 2, GOOD, GOOD):
        faded.data(S, 0, snr_db)
    assert faded.take_items(S) != ()
    hear(weak, 0, 200, WEAK)
    assert weak.take_items(S) == ()


def test_a_request_is_repeated_with_the_same_transaction_and_then_given_up() -> None:
    rate = RateControl()
    hear(rate, 0, FIRST_HURDLE)
    asked = [rate.take_items(S) for _ in range(TRIES)]
    assert len(set(asked)) == 1 and asked[0]
    assert rate.take_items(S) == ()
    # Later it asks again, as a new transaction, after twice as many blocks.
    hear(rate, 0, 2 * FIRST_HURDLE - 1)
    assert rate.take_items(S) == ()
    hear(rate, 0, 1)
    assert rate.take_items(S)[0].transaction == 2


def test_the_first_fast_block_ends_the_request_and_is_confirmed_a_few_times() -> None:
    rate = RateControl()
    hear(rate, 0, FIRST_HURDLE)
    rate.take_items(S)
    hear(rate, 1, 1)
    said = [rate.take_items(S) for _ in range(CONFIRMS + 1)]
    assert said == [(confirm(1),)] * CONFIRMS + [()]


def test_two_lost_fast_blocks_in_a_row_ask_for_the_robust_mode_but_not_collisions() -> None:
    for collided in (False, True):
        rate = RateControl()
        hear(rate, 0, FIRST_HURDLE)
        hear(rate, 1, 5)
        for _ in range(CONFIRMS):
            rate.take_items(S)
        rate.failed(1, collided)
        hear(rate, 1, 1)  # one that arrives in between: not in a row
        rate.failed(1, collided)
        assert rate.take_items(S) == ()
        rate.failed(1, collided)
        expected = () if collided else (RateItem(RateCode.REQUEST, S, 2, 1, 0),)
        assert rate.take_items(S) == expected


def test_failures_in_the_robust_mode_or_before_the_fast_one_ask_for_nothing() -> None:
    rate = RateControl()
    hear(rate, 0, 1)
    for mode in (0, 1, 0, 1):
        rate.failed(mode, False)
    assert rate.take_items(S) == ()


# ----------------------------------------------------------------- the sender


def test_the_sender_obeys_once_and_a_repeat_moves_nothing() -> None:
    rate = RateControl()
    assert rate.mode(S) == 0
    rate.item(ask(1, 1))
    assert rate.mode(S) == 1
    for _ in range(UNANSWERED):
        rate.sent(S, 1, True)
    assert rate.mode(S) == 0  # it went back by itself
    rate.item(ask(1, 1))
    assert rate.mode(S) == 0
    rate.item(ask(2, 1))
    assert rate.mode(S) == 1
    rate.item(ask(3, 0))
    rate.item(ask(2, 1))  # an old one, late
    assert rate.mode(S) == 0


def test_transactions_wrap() -> None:
    rate = RateControl()
    rate.item(ask(255, 1))
    rate.item(ask(0, 0))
    assert rate.mode(S) == 0
    rate.item(ask(255, 1))
    assert rate.mode(S) == 0


def test_without_a_confirmation_every_fast_block_counts() -> None:
    rate = RateControl()
    rate.item(ask(1, 1))
    for _ in range(UNANSWERED):
        assert rate.mode(S) == 1
        rate.sent(S, 1, False)
        rate.heard(S)  # the peer is there, but has not said that it decodes the mode
    assert rate.mode(S) == 0
    rate.item(confirm(1))  # too late: the change is over
    assert rate.mode(S) == 0


def test_once_confirmed_only_unanswered_polls_count() -> None:
    rate = RateControl()
    rate.item(ask(1, 1))
    rate.item(confirm(1))
    for _ in range(10):
        rate.sent(S, 1, False)
    for _ in range(10):
        for _ in range(UNANSWERED - 1):
            rate.sent(S, 1, True)
        rate.heard(S)
    assert rate.mode(S) == 1
    for _ in range(UNANSWERED):
        rate.sent(S, 1, True)
    assert rate.mode(S) == 0


def test_a_confirmation_of_another_change_proves_nothing() -> None:
    rate = RateControl()
    rate.item(ask(4, 1))
    rate.item(confirm(3))
    for _ in range(UNANSWERED):
        rate.sent(S, 1, False)
    assert rate.mode(S) == 0


# ------------------------------------------------- channel, recovery, sessions


def test_a_mode_the_channel_does_not_permit_is_neither_asked_for_nor_used() -> None:
    rate = RateControl()
    rate.item(ask(1, 1))
    assert rate.mode(S) == 1
    rate.permit(frozenset({0}))  # a narrower channel: back at once
    assert rate.mode(S) == 0
    rate.item(ask(2, 1))
    assert rate.mode(S) == 0
    hear(rate, 0, 50)
    assert rate.take_items(S) == ()
    rate.permit(frozenset({0, 1}))
    hear(rate, 0, 1)
    assert rate.take_items(S)[0].requested_mode == 1


def test_a_restart_goes_back_to_the_robust_mode_and_old_requests_stay_old() -> None:
    rate = RateControl()
    rate.item(ask(5, 1))
    hear(rate, 0, FIRST_HURDLE)
    rate.take_items(S)
    rate.restart(S)
    assert rate.mode(S) == 0 and rate.take_items(S) == ()
    rate.item(ask(5, 1))
    assert rate.mode(S) == 0
    hear(rate, 0, FIRST_HURDLE)
    assert rate.take_items(S)[0].transaction == 2


def test_sessions_do_not_touch_each_other_and_old_ones_are_forgotten() -> None:
    rate = RateControl()
    rate.item(ask(1, 1))
    for other in range(MOST_SESSIONS - 1):
        rate.heard(other)
        assert rate.mode(other) == 0
    assert rate.mode(S) == 1
    rate.heard(1000)
    assert len(rate._links) == MOST_SESSIONS and rate.mode(S) == 0


# ------------------------------------------------------- two stations together


class Direction:
    """Data from a sender to a receiver, block by block, over a channel that loses
    blocks by mode; the receiver answers each poll it gets in a robust block."""

    def __init__(self, seed: int, robust: float, fast: float, back: float, snr_db: float) -> None:
        self.rng = random.Random(seed)
        self.arrives = {0: robust, 1: fast}
        self.back, self.snr_db = back, snr_db
        self.sender, self.receiver = RateControl(), RateControl()
        self.modes: list[int] = []
        self.changes = 0

    def blocks(self, n: int, collided: float = 0.0) -> None:
        for _ in range(n):
            mode = self.sender.mode(S)
            self.changes += bool(self.modes) and mode != self.modes[-1]
            self.modes.append(mode)
            self.sender.sent(S, mode, True)
            if self.rng.random() < collided:
                self.receiver.failed(mode, True)
            elif self.rng.random() >= self.arrives[mode]:
                self.receiver.failed(mode, False)
            else:
                self.receiver.data(S, mode, self.snr_db)
                said = self.receiver.take_items(S)
                if self.rng.random() < self.back:
                    self.sender.heard(S)
                    for item in said:
                        self.sender.item(item)

    def fast_share(self, last: int) -> float:
        return sum(self.modes[-last:]) / last


def test_a_good_link_reaches_the_fast_mode_and_keeps_it() -> None:
    d = Direction(1, 1.0, 1.0, 1.0, GOOD)
    d.blocks(100)
    assert d.modes == [0] * FIRST_HURDLE + [1] * (100 - FIRST_HURDLE)


@pytest.mark.parametrize("seed", range(5))
def test_a_link_that_cannot_do_the_fast_mode_does_not_go_back_and_forth(seed: int) -> None:
    # The estimates look good, yet no fast block arrives.
    d = Direction(seed, 1.0, 0.0, 1.0, GOOD)
    d.blocks(400)
    rounds = 400 / (LAST_HURDLE + UNANSWERED)
    assert d.changes / 2 <= rounds + 3
    assert d.fast_share(300) <= 0.2


@pytest.mark.parametrize("seed", range(5))
def test_a_channel_that_gets_worse_and_better_again(seed: int) -> None:
    d = Direction(seed, 0.98, 0.98, 0.95, GOOD)
    d.blocks(60)
    assert d.fast_share(30) > 0.6  # it may just have lost two in a row by chance
    d.arrives[1], d.snr_db = 0.05, WEAK
    d.blocks(60)
    assert d.fast_share(40) < 0.1
    d.arrives[1], d.snr_db = 0.98, GOOD
    d.blocks(100)
    assert d.fast_share(40) > 0.6


@pytest.mark.parametrize("seed", range(5))
def test_the_sender_goes_back_when_nothing_the_receiver_says_arrives(seed: int) -> None:
    d = Direction(seed, 1.0, 1.0, 1.0, GOOD)
    d.blocks(30)
    assert d.modes[-1] == 1
    d.back = 0.0
    d.blocks(UNANSWERED + 1)
    assert d.modes[-1] == 0


@pytest.mark.parametrize("seed", range(5))
def test_collisions_do_not_keep_a_good_link_slow(seed: int) -> None:
    d = Direction(seed, 1.0, 1.0, 1.0, GOOD)
    d.blocks(600, collided=0.25)
    assert d.fast_share(500) > 0.75


def test_each_direction_has_its_own_mode() -> None:
    # A hears B well, and B hears A badly. One RateControl per station serves both.
    a, b = RateControl(), RateControl()
    for _ in range(40):
        for sender, receiver, snr_db in ((a, b, WEAK), (b, a, GOOD)):
            mode = sender.mode(S)
            sender.sent(S, mode, True)
            receiver.heard(S)
            receiver.data(S, mode, snr_db)
            sender.heard(S)
            for item in receiver.take_items(S):
                sender.item(item)
    assert a.mode(S) == 0 and b.mode(S) == 1


def test_a_long_run_of_fast_blocks_forgives_earlier_failures() -> None:
    rate = RateControl()
    for _ in range(4):  # up to the highest hurdle
        hear(rate, 0, LAST_HURDLE)
        for _ in range(TRIES + 1):
            rate.take_items(S)
    hear(rate, 1, PROVEN_AFTER)
    rate.failed(1, False)
    hear(rate, 0, 2 * FIRST_HURDLE)  # one failure: twice the first, not twice the highest
    assert any(i.code is RateCode.REQUEST for i in rate.take_items(S))
