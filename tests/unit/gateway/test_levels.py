# SPDX-License-Identifier: AGPL-3.0-or-later
"""The levels of the station's sound card (T7.9; decision 0132)."""

import asyncio
import errno
import logging
from collections.abc import Coroutine
from typing import Any

import pytest

from pyrsos.gateway.levels import (
    START,
    Heard,
    Levels,
    Mixers,
    NoCard,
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

    def heard_level(self) -> Heard | None:
        return self.heard


class Kept:
    row: tuple[int, int | None] | None = None

    def levels(self) -> tuple[int, int | None] | None:
        return self.row

    def set_levels(self, transmit: int, receive: int | None) -> None:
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
            assert (held.transmit, held.receive, held.stored) == (plays, 60, False)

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
        assert (mixer.plays, mixer.hears) == (45, 0) and again.stored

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
        assert not held.stored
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
            "stored": False,
            "transmit": START,
            "receive": None,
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
