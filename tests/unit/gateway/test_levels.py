# SPDX-License-Identifier: AGPL-3.0-or-later
"""The levels of the station's sound card (T7.9; decision 0132)."""

import asyncio
import errno
import logging
from collections.abc import Coroutine
from typing import Any

import pytest

from pyrsos.gateway.levels import (
    LASTING,
    START,
    Heard,
    Levels,
    Mixers,
    NoCard,
    TransmitCheck,
    burst_for_test,
    dbfs,
    gain,
)
from pyrsos.gateway.sound.alsa import AlsaError


class FakeMixer:
    def __init__(self, transmit: int | None = 80, receive: int | None = 60) -> None:
        self.plays, self.hears = transmit, receive
        self.broken = False

    def _check(self) -> None:
        if self.broken:
            raise AlsaError("cannot open the volumes of hw:1", errno.ENODEV, "No such device")

    def transmit(self) -> int | None:
        self._check()
        return self.plays

    def receive(self) -> int | None:
        self._check()
        return self.hears

    def set_transmit(self, percent: int) -> bool:
        self._check()
        self.plays = percent
        return True

    def set_receive(self, percent: int) -> bool:
        self._check()
        self.hears = percent
        return True


class Card:
    gain = 1.0
    heard: Heard | None = None

    anew = 0

    def heard_level(self) -> Heard | None:
        return self.heard

    def hear_anew(self) -> None:
        self.anew += 1


class Kept:
    row: tuple[int | None, int | None] = (None, None)

    def levels(self) -> tuple[int | None, int | None]:
        return self.row

    def set_levels(self, transmit: int | None, receive: int | None) -> None:
        self.row = transmit, receive


def levels(kept: Kept | None = None) -> Levels:
    async def sent() -> bool:
        return True

    return Levels(kept or Kept(), logging.getLogger("test.levels"), sent)


def run(test: Coroutine[Any, Any, None]) -> None:
    asyncio.run(test)


def test_a_card_is_turned_down_until_its_levels_were_set() -> None:
    async def go() -> None:
        loud, quiet = FakeMixer(transmit=100), FakeMixer(transmit=10)
        for mixer, plays in ((loud, START), (quiet, 10)):
            held = levels()
            await held.opened(Card(), Mixers(mixer, mixer))
            assert mixer.plays == plays and mixer.hears == 60  # what it hears stays as found
            assert (held.transmit, held.receive, held.transmit_checked) == (plays, 60, False)

    run(go())


def test_the_operators_levels_are_kept_and_set_again() -> None:
    async def go() -> None:
        kept, mixer = Kept(), FakeMixer()
        held = levels(kept)
        await held.opened(Card(), Mixers(mixer, mixer))
        await held.change(transmit=45)
        await held.change(receive=0)
        assert (mixer.plays, mixer.hears, kept.row) == (45, 0, (45, 0))
        mixer.plays, mixer.hears = 100, 100  # another program meanwhile
        again = levels(kept)
        await again.opened(Card(), Mixers(mixer, mixer))
        assert (mixer.plays, mixer.hears) == (45, 0) and again.transmit_checked

    run(go())


def test_a_card_without_a_volume_gets_a_quieter_modem() -> None:
    async def go() -> None:
        kept, card = Kept(), Card()
        held = levels(kept)
        await held.opened(card, Mixers(None, None))
        assert card.gain == gain(START) < 0.05 and held.receive is None
        await held.change(transmit=100)
        assert card.gain == 1.0
        with pytest.raises(ValueError, match="no_receive_level"):
            await held.change(receive=50)
        assert kept.row == (100, None)

    run(go())


def test_volumes_that_cannot_be_opened_do_not_stop_the_modem(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def go() -> None:
        mixer, card = FakeMixer(), Card()
        mixer.broken = True
        held = levels()
        await held.opened(card, Mixers(mixer, mixer))
        assert card.gain == gain(START) and held.receive is None
        assert "cannot open the volumes of hw:1" in caplog.text
        held = levels()
        mixer.broken = False
        await held.opened(card, Mixers(mixer, mixer))
        mixer.broken = True  # the card was pulled out
        with pytest.raises(NoCard):
            await held.change(transmit=50)
        assert not held.transmit_checked
        held.closed()
        for refused in (held.change(transmit=50), held.test()):
            with pytest.raises(NoCard):
                await refused

    run(go())


def test_what_is_heard_comes_with_advice() -> None:
    async def go() -> None:
        card, held = Card(), levels()
        assert held.view() == {
            "open": False,
            "transmit": START,
            "transmit_checked": False,
            "receive": None,
            "receive_state": "finding",
            "heard": None,
        }
        await held.opened(card, Mixers())
        for heard, advice in (
            (Heard(-0.5, -30.0), "too_loud"),
            (Heard(-5.0, -15.0), "too_loud"),
            (Heard(-20.0, -40.0), "good"),
            (Heard(-55.0, -70.0), "too_quiet"),
        ):
            card.heard = heard
            assert held.view()["heard"]["advice"] == advice

    run(go())


def test_decibels_of_16_bit_sound() -> None:
    assert dbfs(32_768) == 0 and round(dbfs(3_276.8)) == -20 and round(dbfs(0)) == -90
    assert gain(100) == 1 and round(gain(50), 2) == 0.1 and gain(0) == 0


def test_a_test_burst_carries_the_callsign_and_no_two_are_alike() -> None:
    a, b = burst_for_test("SV1TEU", 124), burst_for_test("SV1TEU", 124)
    assert len(a) == 124 and b"SV1TEU" in a and a != b
    assert len(burst_for_test("SV1TEU", 4)) == 4


LOUD, GOOD, QUIET = Heard(-5.0, -15.0), Heard(-20.0, -40.0), Heard(-60.0, -80.0)


def test_the_gateway_finds_the_receive_level() -> None:
    # Decision 0132: up from too quiet and down from too loud, until it is good; then a
    # silent band changes nothing, and a strong signal only when it lasts.
    async def go() -> None:
        for heard, found, steps in ((QUIET, 90, 3), (LOUD, 30, 3), (GOOD, 60, 0)):
            card, mixer, held = Card(), FakeMixer(), levels()
            await held.opened(card, Mixers(mixer, mixer))
            await held.look()  # nothing was heard yet
            assert held.receive_state == "finding" and mixer.hears == 60
            card.heard, card.anew = heard, 0
            for _ in range(steps):
                await held.look()
                assert held.receive_state == "finding"
            assert card.anew == steps  # what was heard at the old level is forgotten
            card.heard = GOOD
            await held.look()
            assert (mixer.hears, held.receive_state) == (found, "good")
            card.heard = QUIET
            await held.look()
            card.heard = LOUD
            for _ in range(LASTING - 1):
                await held.look()
            assert (mixer.hears, held.receive_state) == (found, "good")
            await held.look()
            assert (mixer.hears, held.receive_state) == (found - 10, "finding")
            assert held.store.levels() == (None, None)  # not the operator's

    run(go())


def test_a_card_that_can_be_turned_no_further_says_so() -> None:
    async def go() -> None:
        for heard, end, state in ((QUIET, 100, "too_quiet"), (LOUD, 0, "too_loud")):
            card, mixer, held = Card(), FakeMixer(), levels()
            await held.opened(card, Mixers(mixer, mixer))
            card.heard = heard
            for _ in range(8):
                await held.look()
            assert (mixer.hears, held.receive_state) == (end, state)
        card.heard = QUIET  # turned down before: up again would only swing
        for _ in range(3):
            await held.look()
        assert (mixer.hears, held.receive_state) == (0, "too_quiet")

    run(go())


def test_the_operators_receive_level_is_left_alone_until_he_gives_it_back() -> None:
    async def go() -> None:
        card, mixer, held = Card(), FakeMixer(), levels()
        await held.opened(card, Mixers(mixer, mixer))
        card.heard = LOUD
        await held.change(receive=80)
        await held.look()
        assert (mixer.hears, held.receive_state) == (80, "operator")
        await held.change(receive="auto")
        assert (mixer.hears, held.receive_state) == (80, "finding")
        await held.look()
        assert mixer.hears == 70 and held.store.levels() == (None, None)
        silent = levels()
        await silent.opened(card, Mixers())
        await silent.look()
        assert silent.receive_state == "radio"  # no volume: the radio's to change

    run(go())


def test_a_store_that_fails_does_not_end_the_search(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("pyrsos.gateway.levels.LOOK_S", 0)

    class Failing(Kept):
        failing = 3

        def levels(self) -> tuple[int | None, int | None]:
            if card.heard is not None and self.failing:
                self.failing -= 1
                raise RuntimeError("disk full")
            return super().levels()

    card = Card()

    async def go() -> None:
        mixer, held = FakeMixer(), levels(Failing())
        await held.opened(card, Mixers(mixer, mixer))
        card.heard = GOOD
        following = asyncio.create_task(held.follow())
        async with asyncio.timeout(5):
            while held._state != "good":
                await asyncio.sleep(0)
        following.cancel()

    run(go())
    assert caplog.text.count("disk full") == 1


def test_a_level_is_tried_for_one_burst_alone() -> None:
    async def go() -> None:
        mixer, played = FakeMixer(), list[int | None]()

        async def send() -> bool:
            played.append(mixer.plays)
            return True

        held = Levels(Kept(), logging.getLogger("test.levels"), send)
        await held.opened(Card(), Mixers(mixer, mixer))
        assert await held.test(70) and await held.test()
        assert played == [70, START] and mixer.plays == START and not held.transmit_checked

    run(go())


@pytest.mark.parametrize(
    ("limit", "silent_below", "state", "level"),
    [
        # the radio limits its power from this level on; below that one it shows none
        (65, 0, "done", 60),
        (200, 0, "done", 100),
        (30, 0, "done", 25),  # too loud from the start: again from far below
        (5, 0, "too_loud", None),
        (90, 55, "done", 80),
        (200, 200, "no_power", None),
    ],
)
def test_the_check_ends_below_the_radios_limit(
    limit: int, silent_below: int, state: str, level: int | None
) -> None:
    # Decision 0132: whatever the meter's scale, the answer is only whether it rose.
    check, before, bursts = TransmitCheck(), 0, 0
    while check.state == "asking":
        bursts += 1
        power = 0 if check.level < silent_below else min(check.level, limit)
        if check.first:
            before = 0
        check.answer("none" if power == 0 else "rose" if power > before else "same")
        before = power
    assert check.state == state and (level is None or check.level == level)
    assert bursts <= 9
