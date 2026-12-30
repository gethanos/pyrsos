# SPDX-License-Identifier: AGPL-3.0-or-later
"""The sound levels of a station with a modem (T7.9; decisions 0132 and 0134).

``Levels`` holds two levels in percent: what the sound card plays towards the radio,
and what it captures from it. They are the card's own volumes (``sound/volume.py``);
where the card has no volume for what it plays, the modem's sound itself is made
quieter. A level the operator set is kept in the store, and is set again each time the
card is opened, whatever another program did to the card meanwhile. The levels belong
to the station and not to the radio's model: the card, the cable and the radio's own
settings all count.

**The receive level** the gateway finds by itself while it listens (``follow``): it
turns a card that is too quiet up, with a margin, and one that is too loud down. Once the
level is good it is only turned down again, and only for sound that stays too loud: the
silence of a band, or of a radio switched off, says nothing about the card. It judges
only where the station works (``work``): some radios give no sound in another mode.

**The transmit level** starts low: until it was checked, the card plays ``START_DB``
below its loudest (``Loudness``). Nobody can know from here whether that is right for a
radio, so the station works with it and says that it was not checked.

**The test burst** checks it. It is a burst of the modem itself, sent as every other
one is: under a grant of the transmit controller, on the frequency the operator chose,
through the same card, at the level kept or at one tried for that burst alone. It is
the operator's own act, so it passes a pause and a busy channel. The operator reads the
radio's power meter (``TransmitCheck``); the gateway does not, since a command to the
radio during a transmission could delay the release of PTT by CAT (decision 0089).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import secrets
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, NamedTuple, Protocol

from pyrsos.gateway.sound.aside import aside
from pyrsos.gateway.sound.stream import SoundError
from pyrsos.gateway.sound.volume import Mixer

START_DB = -36.0  # of the loudest: where a level that was not checked is, and a check starts
SOFTWARE_DB = 40  # the range of the modem's own level, where the card has no volume
SEARCH_DB, RISE_DB = 6.0, 3.0  # a check's steps, until the radio shows power and then
LIMITED_DB = 1.5  # so much less power than the level asks for: the radio may be at its limit
FURTHER_DB = 1.0  # and so much less again with the next burst: it is
BACK_DB = 12.0  # down to where it starts again, if its first burst was at the limit
STEP_ERROR_DB = 0.5  # a card's steps seldom meet a level exactly
LOUD_PEAK_DBFS = -1.0  # at or above it the sound was clipped, or nearly
LOUD_DBFS = -20.0  # above it little room is left for a signal over the noise
QUIET_DBFS = -60.0  # below it a weak station is lost in the steps of 16-bit sound
AIM_DBFS = -50.0  # turning up goes on to here

LOOK_S = 2.5  # longer than what a level is measured over
STEP = 10  # percent at a time, until the level is good
LASTING = 12  # looks in a row that find it too loud, before a good level is given up

CHECK_ENDS = {  # how a check of the transmit level ends without one
    "too_loud": (
        "Even the lowest level is too loud for the radio: lower the level of its data input, in the"
        " radio's menu, and check again."
    ),
    "no_power": (
        "The radio shows no power: check the audio cable, the radio's data mode and the level of"
        " its data input, then check again."
    ),
}


LOUDEST = (  # after a check that ends there: the radio did not come to its limit
    "That is the sound card's loudest. If the radio gives less power than it is set to,"
    " raise the level of its data input, in the radio's menu, and check again."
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


def gain(percent: int) -> float:
    """The modem's own level for a card that has no volume: 100 percent is all of it."""
    return float(10 ** ((percent - 100) / 100 * SOFTWARE_DB / 20)) if percent else 0.0


SOFTWARE = (-math.inf, *((p - 100) / 100 * SOFTWARE_DB for p in range(1, 101)))


class Loudness:
    """How loud a card plays at each percent of its volume, in dB below its loudest. A
    card that does not say is taken to be like the modem's own level."""

    def __init__(self, decibels: Sequence[float] = SOFTWARE) -> None:
        self.db = tuple(d - decibels[-1] for d in decibels)
        audible = (p for p in range(1, 100) if self.db[p] > self.db[0])
        self.lowest = next(audible, 100)  # the first step of the card that is not its lowest

    @property
    def start(self) -> int:
        return self._reaching(START_DB)

    def louder(self, percent: int, db: float) -> int:
        return max(self._reaching(self.db[percent] + db), min(100, percent + 1))

    def quieter(self, percent: int, db: float) -> int:
        """Not below the lowest level that can be heard."""
        most = self.db[percent] - db + STEP_ERROR_DB
        return max(
            (p for p in range(self.lowest, percent) if self.db[p] <= most), default=self.lowest
        )

    def _reaching(self, db: float) -> int:
        levels = range(self.lowest, 101)
        return next((p for p in levels if self.db[p] >= db - STEP_ERROR_DB), 100)


class TransmitCheck:
    """Finds the transmit level from the power the operator reads on the radio's meter.

    The bursts get louder step by step, and the power should rise as much as the level
    does: 3 dB is twice the power. Where it stays ``LIMITED_DB`` behind, the radio limits
    the sound, which spoils the signal, although its power may still rise a little. The
    level is the last one before that (decision 0140). One reading does not decide it, since
    a small power is easily misread: one more, louder burst does. At the limit its power is
    further behind; after a wrong reading it is not, and the check goes on from it
    (decision 0169). It goes by the power because every
    radio shows it; what an ALC meter shows, and which way it moves, differs between them.
    If the second burst that shows power is at the limit already, the first may have been at the
    limit: the level is a step below it when the burst before it showed none, and otherwise
    the check starts again from further below."""

    def __init__(self, loudness: Loudness) -> None:
        self.loudness = loudness
        self.level = loudness.start
        self.state = "asking"  # "done", "too_loud", "no_power"
        self._silent = False  # the burst before the first power showed none
        self._clean: dict[int, float] = {}  # the levels whose power rose as it should: watts
        self._gain_db = -math.inf  # the most power for a level, among those
        self._doubted: tuple[int, float] | None = None  # the last burst was behind: watts

    @property
    def first(self) -> bool:
        """No power was seen yet, so there is nothing to compare the next burst with."""
        return not self._clean

    @property
    def watts(self) -> float | None:
        """What the operator read at the present level; None if that was not tried."""
        return self._clean.get(self.level)

    @property
    def loudest(self) -> bool:
        """The card can play no louder, so only the radio's own input level is left."""
        return self.loudness.db[self.level] == 0

    def answer(self, watts: float) -> None:
        """The highest power the last burst showed; 0: none at all."""
        if self.state != "asking":
            return
        if watts > 0:
            behind_db = self._gain_db - self._gain(self.level, watts)
            if self._doubted is not None:
                level, before = self._doubted
                if behind_db - (self._gain_db - self._gain(level, before)) >= FURTHER_DB:
                    self._limited()
                    return
                self._clean[level], self._doubted = before, None
                self._gain_db = self._gain(self.level, watts)
            elif behind_db >= LIMITED_DB:
                if self.loudest:
                    self._limited()
                    return
                self._doubted = self.level, watts
                self.level = self.loudness.louder(self.level, RISE_DB)
                return
            self._gain_db = max(self._gain_db, self._gain(self.level, watts))
            self._clean[self.level] = watts
        else:
            self._silent = self._silent or self.first
        if self.loudest:
            self.state = "no_power" if self.first else "done"
        else:
            self.level = self.loudness.louder(self.level, SEARCH_DB if self.first else RISE_DB)

    def _gain(self, level: int, watts: float) -> float:
        return 10 * math.log10(watts) - self.loudness.db[level]

    def _limited(self) -> None:
        self._doubted = None
        lowest = min(self._clean)
        if len(self._clean) > 1:
            self.level, self.state = max(self._clean), "done"
        elif self._silent:
            self.level, self.state = self.loudness.quieter(lowest, RISE_DB), "done"
        elif lowest > self.loudness.lowest:
            self.level = self.loudness.quieter(lowest, BACK_DB)
            self._clean, self._gain_db = {}, -math.inf
        else:
            self.state = "too_loud"


class Card(Protocol):
    """What the levels need of the open sound card."""

    gain: float

    def heard_level(self) -> Heard | None: ...
    def hear_anew(self) -> None: ...


class Kept(Protocol):
    """The store, as far as the levels need it."""

    def levels(self) -> tuple[int | None, int | None]: ...
    def set_levels(self, transmit: int | None, receive: int | None) -> None: ...


@dataclass(frozen=True, slots=True)
class Mixers:
    """The volumes of the card that plays and of the one that captures, which are
    usually the same; None for a device that has none of its own."""

    output: Mixer | None = None
    input: Mixer | None = None


class NoCard(Exception):
    """The sound card is not open."""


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
        self.check: TransmitCheck | None = None  # the one under way
        self.loudness = Loudness()
        self.transmit = self.loudness.start
        self.receive: int | None = None
        self.working = False  # the station is on its frequency and in its mode
        self._mixers = Mixers()
        self._own_volume = False  # the card's, not the modem's own level
        self._busy = asyncio.Lock()
        self._state = "finding"  # of the receive level, while the gateway sets it
        self._lowered = False  # it was turned down, so it is not turned up again
        self._loud_for = 0  # looks in a row

    @property
    def transmit_checked(self) -> bool:
        return self.store.levels()[0] is not None

    @property
    def receive_state(self) -> str:
        """Who sets the level the card hears at, and how that goes: "operator"; "radio" for
        a card without such a volume; or by the gateway, "finding", "good", and "too_loud"
        or "too_quiet" for a card that can be turned no further. "waiting": what the card
        hears does not count while the station does not work."""
        if self.card is None:
            return "finding"
        if self.receive is not None and self.store.levels()[1] is not None:
            return "operator"
        if not self.working and self._state != "good":
            return "waiting"
        return "radio" if self.receive is None else self._state

    def work(self, working: bool) -> None:
        """Whether the station works now: what the card heard before no longer counts."""
        self.working = working
        self._loud_for = 0
        if working and self.card is not None:
            self.card.hear_anew()

    async def opened(self, card: Card, mixers: Mixers) -> None:
        """The card was opened: the stored levels are set again."""
        async with self._busy:
            self.card, self._mixers = card, mixers
            kept = self.store.levels()
            plays = await self._ask(mixers.output, "transmit")
            hears = await self._ask(mixers.input, "receive")
            self._own_volume = plays is not None
            self.loudness = await self._loudness(mixers.output)
            self._state, self._lowered, self._loud_for = "finding", False, 0
            transmit = self.loudness.start if kept[0] is None else kept[0]
            receive = hears if hears is None or kept[1] is None else kept[1]
            try:
                await self._set(Settings(transmit, receive))
            except SoundError as e:  # it plays as loud as it was left; the operator is told
                self.receive = hears
                self.log.error("the sound card's levels were not set: %s", e)

    def closed(self) -> None:
        self.card, self.receive = None, None

    async def _ask(self, mixer: Mixer | None, what: str) -> int | None:
        if mixer is None:
            return None
        try:
            percent: int | None = await aside(getattr(mixer, what))
            return percent
        except SoundError as e:
            self.log.warning("%s", e)
            return None

    async def _loudness(self, mixer: Mixer | None) -> Loudness:
        if not self._own_volume or mixer is None:
            return Loudness()
        try:
            decibels = await aside(mixer.loudness)
        except SoundError as e:
            self.log.warning("%s", e)
            decibels = None
        return Loudness() if decibels is None else Loudness(decibels)

    async def _set(self, wanted: Settings) -> None:
        assert self.card is not None
        output, input_ = self._mixers.output, self._mixers.input
        if self._own_volume and output is not None:
            self.card.gain = 1.0
            await aside(output.set_transmit, wanted.transmit)
        else:
            self.card.gain = gain(wanted.transmit)
        if wanted.receive is not None and input_ is not None:
            await aside(input_.set_receive, wanted.receive)
        if self.receive is not None and wanted.receive != self.receive:
            self.card.hear_anew()
        self.transmit, self.receive = wanted

    async def change(self, transmit: int | None = None, receive: int | str | None = None) -> None:
        """The operator's levels; None leaves one as it is, and with "auto" the gateway
        finds the one the card hears at. Raises NoCard, and ValueError for a level the card
        does not have."""
        async with self._busy:
            if self.card is None:
                raise NoCard
            if receive is not None and self.receive is None:
                raise ValueError("no_receive_level")
            by_hand = receive if isinstance(receive, int) else None
            await self._try(
                Settings(
                    self.transmit if transmit is None else transmit,
                    self.receive if by_hand is None else by_hand,
                )
            )
            kept = self.store.levels()
            self.store.set_levels(
                kept[0] if transmit is None else transmit,
                kept[1] if receive is None else by_hand,
            )
            if receive is not None:
                self._state, self._lowered, self._loud_for = "finding", False, 0

    async def _try(self, wanted: Settings) -> None:
        try:
            await self._set(wanted)
        except SoundError as e:
            self.log.error("the levels were not set: %s", e)
            raise NoCard from e

    async def test(self, transmit: int | None = None) -> bool:
        """One burst of the modem, at the level set or at
        ``transmit``, which holds for that burst alone. Raises NoCard and TxDenied."""
        if self.card is None:
            raise NoCard
        if transmit is None:
            return await self.send_test()
        async with self._busy:
            before = self.transmit
            await self._try(Settings(transmit, self.receive))
            try:
                return await self.send_test()
            finally:
                if self.card is not None:
                    await self._try(Settings(before, self.receive))

    # ------------------------------------------------------ the receive level

    async def follow(self) -> None:
        """Finds the receive level while the card is open, until cancelled."""
        failed = False
        while True:
            await asyncio.sleep(LOOK_S)
            try:
                await self.look()
            except Exception as e:  # such as a store that fails: said once, and tried again
                if not failed:
                    self.log.error("the receive level is not looked after now: %r", e)
                failed = True
            else:
                failed = False

    async def look(self) -> None:
        """One look at what the card hears, and one step if it needs one."""
        if self.card is None or not self.working:
            return
        if self.receive is None or self.store.levels()[1] is not None:
            return
        heard = self.card.heard_level()
        if heard is None:
            return
        self._loud_for = self._loud_for + 1 if heard.advice == "too_loud" else 0
        if self._state == "good" and self._loud_for < LASTING:
            return
        if heard.advice == "good" and (heard.rms_dbfs >= AIM_DBFS or self._final):
            self._state = "good"
            self.log.info("receive level found: %d percent, %.0f dB", self.receive, heard.rms_dbfs)
            return
        step = -STEP if heard.advice == "too_loud" else 0 if self._lowered else STEP
        receive = min(100, max(0, self.receive + step))
        if receive == self.receive:
            self._state = heard.advice  # it goes no further
            return
        self._state = "finding"
        self._lowered = self._lowered or step < 0
        async with self._busy:
            if self.card is None or self.store.levels()[1] is not None:
                return  # the operator set it, or the card was closed, meanwhile
            with contextlib.suppress(NoCard):  # said in the log; tried again at the next look
                await self._try(Settings(self.transmit, receive))

    @property
    def _final(self) -> bool:
        """It is not turned up any further."""
        return self._lowered or self.receive == 100

    def view(self) -> dict[str, Any]:
        heard = None if self.card is None else self.card.heard_level()
        return {
            "open": self.card is not None,
            "transmit": self.transmit,
            "transmit_checked": self.transmit_checked,
            "receive": self.receive,
            "receive_state": self.receive_state,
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
    "CHECK_ENDS",
    "LOOK_S",
    "START_DB",
    "Heard",
    "Kept",
    "Levels",
    "Loudness",
    "Mixers",
    "NoCard",
    "Settings",
    "TransmitCheck",
    "dbfs",
    "gain",
    "burst_for_test",
]
