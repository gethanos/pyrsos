# SPDX-License-Identifier: AGPL-3.0-or-later
"""The sound levels of a station with a modem (T7.9; decision 0132).

``Levels`` holds two levels in percent: what the sound card plays towards the radio,
and what it captures from it. They are the card's own volumes (``sound/volume.py``);
where the card has no volume for what it plays, the modem's sound itself is made
quieter. The operator sets them while the gateway runs, the store keeps them, and
they are set again each time the card is opened, whatever another program did to the
card meanwhile.

**Until the levels were set,** a card that plays louder than ``START`` percent is
turned down to it, so that the first transmission does not overdrive the radio.

**The test burst** is a burst of the modem itself, sent as every other one is: under a
grant of the transmit controller, on the frequency the operator chose, through the
same card. It is the operator's own act, so it passes a pause and a busy channel, and
it goes into a dummy load. The radio's meters say whether the level is right; the
gateway does not read them, since a command to the radio during a transmission could
delay the release of PTT by CAT (decision 0089).
"""

from __future__ import annotations

import asyncio
import logging
import math
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, NamedTuple, Protocol

from pyrsos.gateway.sound.alsa import AlsaError
from pyrsos.gateway.sound.volume import Mixer

START = 30  # percent; provisional until T7.10
SOFTWARE_DB = 40  # the range of the modem's own level, where the card has no volume
LOUD_PEAK_DBFS = -1.0  # at or above it the sound was clipped, or nearly
LOUD_DBFS = -20.0  # above it little room is left for a signal over the noise
QUIET_DBFS = -60.0  # below it a weak station is lost in the steps of 16-bit sound

HOW_TO_RECEIVE = (
    "With only noise on the frequency, the level heard should read between -60 and -20 dB, and"
    " the loudest signals should stay below 0."
)
HOW_TO_TRANSMIT = (
    "Set the radio's power low and connect a dummy load. Send a test burst and watch the radio's"
    " meters: raise the level until the power no longer rises or the ALC begins to act, then"
    " lower it until the ALC does nothing."
)


class Settings(NamedTuple):
    transmit: int
    receive: int | None  # None: the card has no volume for what it captures


class Heard(NamedTuple):
    """The sound captured in the last moments, in dB below the largest the card has."""

    peak_dbfs: float
    rms_dbfs: float

    @property
    def advice(self) -> str:
        if self.peak_dbfs >= LOUD_PEAK_DBFS or self.rms_dbfs > LOUD_DBFS:
            return "too_loud"
        return "too_quiet" if self.rms_dbfs < QUIET_DBFS else "good"


class Card(Protocol):
    """What the levels need of the open sound card."""

    gain: float

    def heard_level(self) -> Heard | None: ...


class Kept(Protocol):
    """The store, as far as the levels need it."""

    def levels(self) -> tuple[int, int | None] | None: ...
    def set_levels(self, transmit: int, receive: int | None) -> None: ...


@dataclass(frozen=True, slots=True)
class Mixers:
    """The volumes of the card that plays and of the one that captures, which are
    usually the same; None for a device that has none of its own."""

    output: Mixer | None = None
    input: Mixer | None = None


class NoCard(Exception):
    """The sound card is not open."""


def gain(percent: int) -> float:
    """The modem's own level for a card that has no volume: 100 percent is all of it."""
    return float(10 ** ((percent - 100) / 100 * SOFTWARE_DB / 20)) if percent else 0.0


class Levels:
    def __init__(
        self,
        store: Kept,
        log: logging.Logger,
        send_test: Callable[[], Awaitable[bool]],
    ) -> None:
        self.store = store
        self.log = log
        self.send_test = send_test  # raises TxDenied; True: the burst went out whole
        self.card: Card | None = None
        self.transmit = START
        self.receive: int | None = None
        self._mixers = Mixers()
        self._own_volume = False  # the card's, not the modem's own level
        self._busy = asyncio.Lock()

    @property
    def stored(self) -> bool:
        return self.store.levels() is not None

    async def opened(self, card: Card, mixers: Mixers) -> None:
        """The card was opened: the stored levels are set again."""
        async with self._busy:
            self.card, self._mixers = card, mixers
            kept = self.store.levels()
            plays = await self._ask(mixers.output, "transmit")
            hears = await self._ask(mixers.input, "receive")
            self._own_volume = plays is not None
            if kept is not None:
                wanted = Settings(kept[0], None if hears is None else kept[1])
            elif plays is None or plays <= START:
                wanted = Settings(START if plays is None else plays, None)
            else:
                self.log.info("sound card turned down from %d to %d percent", plays, START)
                wanted = Settings(START, None)
            try:
                await self._set(wanted)
            except AlsaError as e:  # it plays as loud as it was left; the operator is told
                self.log.error("the sound card's levels were not set: %s", e)
            if self.receive is None:
                self.receive = hears  # as the card was found

    def closed(self) -> None:
        self.card, self.receive = None, None

    async def _ask(self, mixer: Mixer | None, what: str) -> int | None:
        if mixer is None:
            return None
        try:
            percent: int | None = await asyncio.to_thread(getattr(mixer, what))
            return percent
        except AlsaError as e:
            self.log.warning("%s", e)
            return None

    async def _set(self, wanted: Settings) -> None:
        assert self.card is not None
        output, input_ = self._mixers.output, self._mixers.input
        if self._own_volume and output is not None:
            self.card.gain = 1.0
            await asyncio.to_thread(output.set_transmit, wanted.transmit)
        else:
            self.card.gain = gain(wanted.transmit)
        if wanted.receive is not None and input_ is not None:
            await asyncio.to_thread(input_.set_receive, wanted.receive)
        self.transmit, self.receive = wanted

    async def change(self, transmit: int | None = None, receive: int | None = None) -> None:
        """The operator's levels; None leaves one as it is. Raises NoCard, and
        ValueError for a level the card does not have."""
        async with self._busy:
            if self.card is None:
                raise NoCard
            if receive is not None and self.receive is None:
                raise ValueError("no_receive_level")
            wanted = Settings(
                self.transmit if transmit is None else transmit,
                self.receive if receive is None else receive,
            )
            try:
                await self._set(wanted)
            except AlsaError as e:
                self.log.error("the levels were not set: %s", e)
                raise NoCard from e
            self.store.set_levels(*wanted)

    async def test(self) -> bool:
        """One burst of the modem into the dummy load. Raises NoCard and TxDenied."""
        if self.card is None:
            raise NoCard
        return await self.send_test()

    def view(self) -> dict[str, Any]:
        heard = None if self.card is None else self.card.heard_level()
        return {
            "open": self.card is not None,
            "stored": self.stored,
            "transmit": self.transmit,
            "receive": self.receive,
            "heard": None
            if heard is None
            else {
                "peak_dbfs": round(heard.peak_dbfs, 1),
                "rms_dbfs": round(heard.rms_dbfs, 1),
                "advice": heard.advice,
            },
        }


def dbfs(value: float) -> float:
    """``value`` of 16-bit sound; digital silence reads as the smallest step."""
    return 20 * math.log10(max(value, 1.0) / 32_768)


def burst_for_test(callsign: str, size: int) -> bytes:
    """What a test burst carries: no frame of the protocol, so nobody who hears it
    takes it for one, with the callsign in it. The rest is random, since equal bytes
    would not sound like a burst of data."""
    text = f"level test {callsign} ".encode("ascii")[:size]
    return text + secrets.token_bytes(size - len(text))


__all__ = [
    "HOW_TO_RECEIVE",
    "HOW_TO_TRANSMIT",
    "START",
    "Heard",
    "Kept",
    "Levels",
    "Mixers",
    "NoCard",
    "Settings",
    "dbfs",
    "gain",
    "burst_for_test",
]
