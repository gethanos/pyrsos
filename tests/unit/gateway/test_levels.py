# SPDX-License-Identifier: AGPL-3.0-or-later
"""The levels of the station's sound card (T7.9; decisions 0132 and 0134)."""

import asyncio
import ctypes
import errno
import logging
from collections.abc import Coroutine
from typing import Any, cast

import pytest

from pyrsos.gateway.levels import (
    LASTING,
    Heard,
    Levels,
    Loudness,
    Mixers,
    NoCard,
    TransmitCheck,
    burst_for_test,
    dbfs,
    gain,
)
from pyrsos.gateway.sound.alsa import AlsaError
from pyrsos.gateway.sound.volume import _Control

# A card with 38 steps of 1 dB, as the one on the G90 has.
STEPS = Loudness([-37.0 + round(37 * p / 100) for p in range(101)])
START = Loudness().start  # of a card that does not say how loud it plays


class FakeMixer:
    plays_at: tuple[float, ...] | None = None

    def __init__(self, transmit: int | None = 80, receive: int | None = 60) -> None:
        self.plays, self.hears = transmit, receive
        self.broken = False

    def _check(self) -> None:
        if self.broken:
            raise AlsaError("cannot open the volumes of hw:1", errno.ENODEV, "No such device")

    def transmit(self) -> int | None:
        self._check()
        return self.plays

    def loudness(self) -> tuple[float, ...] | None:
        return self.plays_at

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

    held = Levels(kept or Kept(), logging.getLogger("test.levels"), sent)
    held.work(True)
    return held


def run(test: Coroutine[Any, Any, None]) -> None:
    asyncio.run(test)


def test_a_card_starts_low_until_its_transmit_level_was_set() -> None:
    # Decision 0134: 36 dB below its loudest, however its percent are spread.
    async def go() -> None:
        for plays_at, start in ((None, 9), (STEPS.db, 2)):
            for before in (100, 1, 0):
                mixer, held = FakeMixer(transmit=before), levels()
                mixer.plays_at = plays_at
                await held.opened(Card(), Mixers(mixer, mixer))
                assert mixer.plays == start and mixer.hears == 60  # what it hears stays as found
                assert (held.transmit, held.receive, held.transmit_checked) == (start, 60, False)

    run(go())


def test_what_alsa_says_of_a_cards_volume() -> None:
    class Library:
        says = True

        def snd_mixer_selem_get_playback_volume_range(self, _: int, low: Any, high: Any) -> int:
            low._obj.value, high._obj.value = 0, 37
            return 0

        def snd_mixer_selem_ask_playback_vol_dB(self, _: int, value: int, db: Any) -> int:
            db._obj.value = 100 * (value - 37)
            return 0 if self.says else -errno.EINVAL

    lib = Library()
    speaker = _Control(cast(ctypes.CDLL, lib), 1, "Speaker")
    assert speaker.decibels("playback") == STEPS.db
    lib.says = False
    assert speaker.decibels("playback") is None


def test_how_loud_a_card_plays() -> None:
    assert STEPS.db[STEPS.start] == -36 and STEPS.lowest == STEPS.start
    assert STEPS.db[STEPS.louder(STEPS.start, 3)] == -33
    assert STEPS.db[STEPS.quieter(50, 3)] == STEPS.db[50] - 3
    assert STEPS.louder(99, 3) == 100 and STEPS.quieter(4, 12) == STEPS.lowest
    small = Loudness([-9999.0, *(-20.0 + p / 5 for p in range(1, 101))])  # silent at 0
    assert small.start == small.lowest == 1
    coarse = Loudness([-40.0 + 10 * round(4 * p / 100) for p in range(101)])
    assert [coarse.db[coarse.louder(p, 3)] for p in (20, 40, 65)] == [-20, -10, 0]
    assert Loudness([0.0] * 101).start == 100  # nothing to choose between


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


def test_the_receive_level_is_judged_only_where_the_station_works() -> None:
    # Decision 0134: a radio may give no sound in another mode, which is no fault of the
    # card or its cable.
    async def go() -> None:
        for mixers in (Mixers(None, FakeMixer()), Mixers()):
            card, held = Card(), levels()
            await held.opened(card, mixers)
            held.work(False)
            card.heard = QUIET
            for _ in range(3):
                await held.look()
            assert held.receive_state == "waiting" and held.receive in (60, None)
            card.anew = 0
            held.work(True)
            assert card.anew == 1 and held.receive_state in ("finding", "radio")
        card, mixer, held = Card(), FakeMixer(), levels()
        await held.opened(card, Mixers(mixer, mixer))
        card.heard = GOOD
        await held.look()
        held.work(False)
        card.heard = LOUD
        for _ in range(2 * LASTING):
            await held.look()
        assert (held.receive_state, mixer.hears) == ("good", 60)

    run(go())


def test_the_receive_level_is_turned_up_with_a_margin() -> None:
    # Decision 0134: -59 dB is not too quiet, but one step more of noise would be.
    async def go() -> None:
        card, mixer, held = Card(), FakeMixer(receive=30), levels()
        await held.opened(card, Mixers(mixer, mixer))
        for rms, hears, state in (
            (-59.1, 40, "finding"),
            (-52.0, 50, "finding"),
            (-48.0, 50, "good"),
        ):
            card.heard = Heard(-30.0, rms)
            await held.look()
            assert (mixer.hears, held.receive_state) == (hears, state)
        mixer.hears = 100
        await held.opened(card, Mixers(mixer, mixer))
        card.heard = Heard(-30.0, -59.1)
        await held.look()
        assert held.receive_state == "good"  # it goes no further, and will do

    run(go())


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


def watts(level_db: float, limit_db: float = 99, silent_below_db: float = -99) -> float:
    """What a radio shows that gives 4 W at -36 dB, read to the whole watt above 2."""
    if level_db < silent_below_db:
        return 0
    power = 4 * 10 ** ((min(level_db, limit_db) + 36) / 10)
    return round(power) if power > 2 else round(power, 1)


@pytest.mark.parametrize(
    ("limit_db", "silent_below_db", "state", "level_db"),
    [
        # the radio limits its power from this level on; below that one it shows none
        (-32, -99, "done", -33),
        (-20, -99, "done", -21),
        (99, -99, "done", 0),
        (-36, -99, "too_loud", None),
        (-3, -10, "done", -3),
        (-10, -10, "done", -9),  # where it shows power it is limited already: below that
        (99, 99, "no_power", None),
    ],
)
def test_the_check_ends_below_the_radios_limit(
    limit_db: int, silent_below_db: int, state: str, level_db: int | None
) -> None:
    check, bursts = TransmitCheck(STEPS), 0
    while check.state == "asking":
        bursts += 1
        check.answer(watts(STEPS.db[check.level], limit_db, silent_below_db))
    assert check.state == state and bursts <= 14
    assert level_db is None or STEPS.db[check.level] == level_db
    assert check.loudest == (level_db == 0 or state == "no_power")


@pytest.mark.parametrize("read", [(4, 7, 11, 15, 17, 20, 20), (4, 8, 10, 10)])
def test_the_check_ends_where_a_real_radio_begins_to_limit(read: tuple[int, ...]) -> None:
    # Decision 0140: the G90's meter, set to 20 W and to 10 W. Its power goes on rising long
    # after it no longer doubles with each burst.
    check, bursts = TransmitCheck(STEPS), 0
    while check.state == "asking":
        check.answer(read[bursts])
        bursts += 1
    assert check.state == "done" and STEPS.db[check.level] == -33 and bursts == 4
    assert check.watts == read[1]


def test_a_check_that_starts_at_the_limit_starts_again_from_below() -> None:
    card = Loudness([-60.0 + 0.6 * p for p in range(101)])
    check = TransmitCheck(card)
    first = check.level
    for _ in range(3):
        check.answer(5)
    assert check.state == "asking" and check.first
    assert round(card.db[check.level] - card.db[first]) == -12
    check.answer(0)
    for _ in range(3):
        check.answer(5)  # the burst before it showed no power: the limit is between
    assert check.state == "done" and card.db[check.level] < card.db[first] - 6
    assert check.watts is None  # that level itself was not tried


@pytest.mark.parametrize(
    ("read", "kept"),
    [
        ((0.2, 0.4, 0.8, 1.1, 3.2, 6.4, 12, 16, 17, 17), 12),  # one reading too low
        ((0.3, 0.4, 0.8, 1.6, 3.2, 6.4, 12, 16, 17, 17), 12),  # the first one too high
        ((0.2, 0.4, 0.8, 1.6, 1.7, 1.7), 1.6),  # a radio that is set to so little
    ],
)
def test_one_small_power_misread_does_not_end_the_check(
    read: tuple[float, ...], kept: float
) -> None:
    # Decision 0169: a Yaesu FT-991 whose check ended at 1.5 W gave 10 W at a higher level.
    check, bursts = TransmitCheck(STEPS), 0
    while check.state == "asking":
        check.answer(read[bursts])
        bursts += 1
    assert check.state == "done" and check.watts == kept
