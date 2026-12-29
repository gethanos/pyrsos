# SPDX-License-Identifier: AGPL-3.0-or-later
"""A sound card's own volumes on Windows (decision 0154): what ``volume.py`` does with
ALSA's mixer.

Percent are of the card's range in dB, in even steps. Only a volume that the card itself
has counts: Windows' own is left out in exclusive mode, so a card without one is made
quieter in the modem's sound. A card's parts are read from its topology: the ways into
what it plays, and what the captured sound passes through. A way that starts at an input
plays the input to the output; it is muted. Automatic gain is switched off.
"""

from __future__ import annotations

import contextlib
import ctypes
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass

from pyrsos.gateway.sound.com import Com, ComError, device
from pyrsos.gateway.sound.wasapi import WasapiError

VOLUME = "5CDF2C82-841E-4546-9722-0CF74078229A"
TOPOLOGY = "2A07407E-6497-4A18-9787-32F79BD0D98F"
CONNECTOR = "9C2C4058-23F5-41DE-877A-DF3AF236A09E"
PART = "AE2DE0E4-5BCA-4F2D-AA46-5D13F8FDB3A9"
AUTOMATIC = "85401FD4-6DE4-4B9D-9869-2D6753A82F3C"
MUTE = "DF45AEEA-B74A-4B6B-AFAD-2366B6AA012E"

_HARDWARE_VOLUME = 1
_JACKS = (1, 2)  # kinds of connector that lead out of the card, not to a program
_INTO, _OUT_OF = 10, 11  # the parts before one, and after it
_DEEP = 32  # more parts in a row than any card has

_FLOAT, _BOOL = ctypes.c_float, ctypes.c_int


@dataclass(frozen=True, slots=True)
class Part:
    """A part of the card, on a way through it."""

    id: int
    jack: bool  # a socket, or a microphone or speaker of its own
    part: Com


def side_ways(ways: Iterable[tuple[Part, ...]]) -> list[Part]:
    """The parts of the ways into the output that start at an input, and that no way from a
    program passes: muting them quiets the input alone."""
    from_input: list[tuple[Part, ...]] = []
    from_program: set[int] = set()
    for way in ways:
        if way and way[-1].jack and len(way) > 1:
            from_input.append(way)
        else:
            from_program.update(p.id for p in way)
    return [p for way in from_input for p in way if p.id not in from_program]


class WindowsMixer:
    """The volumes of a card with the endpoints ``output`` and ``input_``. It is opened anew
    for each call, so that a volume another program has set is seen."""

    def __init__(
        self,
        output: str | None,
        input_: str | None,
        title: str | None = None,
        find: Callable[[str], Com] = device,
    ) -> None:
        self.output, self.input = output, input_
        self.title = title or "the sound card"
        self._find = find

    @contextlib.contextmanager
    def _device(self, endpoint: str) -> Iterator[Com]:
        try:
            with self._find(endpoint) as found:
                yield found
        except ComError as e:
            raise WasapiError(f"cannot open the volumes of {self.title}", e.code) from None

    @contextlib.contextmanager
    def _volume(self, endpoint: str | None) -> Iterator[Com | None]:
        """None: the card has no volume of its own."""
        if endpoint is None:
            yield None
            return
        with self._device(endpoint) as found, found.activate(3, VOLUME) as volume:
            yield volume if volume.number(19, ctypes.c_uint32) & _HARDWARE_VOLUME else None

    @staticmethod
    def _range(volume: Com) -> tuple[float, float]:
        low, high, step = _FLOAT(), _FLOAT(), _FLOAT()
        volume.method(20, *[ctypes.POINTER(_FLOAT)] * 3)(
            ctypes.byref(low), ctypes.byref(high), ctypes.byref(step)
        )
        return low.value, high.value

    def _percent(self, endpoint: str | None) -> int | None:
        with self._volume(endpoint) as volume:
            if volume is None:
                return None
            low, high = self._range(volume)
            if high <= low:
                return None
            now: float = volume.number(8, _FLOAT)
            return round(100 * (now - low) / (high - low))

    def _set(self, endpoint: str | None, percent: int) -> bool:
        with self._volume(endpoint) as volume:
            if volume is None:
                return False
            low, high = self._range(volume)
            volume.method(6, _FLOAT, ctypes.c_void_p)(low + (high - low) * percent / 100, None)
            volume.method(14, _BOOL, ctypes.c_void_p)(0, None)
        self._quiet_input()
        return high > low

    def transmit(self) -> int | None:
        return self._percent(self.output)

    def receive(self) -> int | None:
        return self._percent(self.input)

    def set_transmit(self, percent: int) -> bool:
        return self._set(self.output, percent)

    def set_receive(self, percent: int) -> bool:
        return self._set(self.input, percent)

    def loudness(self) -> tuple[float, ...] | None:
        with self._volume(self.output) as volume:
            if volume is None:
                return None
            low, high = self._range(volume)
        return tuple(low + (high - low) * p / 100 for p in range(101)) if high > low else None

    # --------------------------------------------------------- the card's parts

    def _quiet_input(self) -> None:
        """The input is not played to the output, and its volume is nobody else's."""
        with self.ways(self.output, _INTO) as ways:
            for part in side_ways(ways):
                _switch(part.part, MUTE, 3, True)
        with self.ways(self.input, _OUT_OF) as ways:
            for part in {p.id: p for way in ways for p in way}.values():
                _switch(part.part, AUTOMATIC, 4, False)

    @contextlib.contextmanager
    def ways(self, endpoint: str | None, onward: int) -> Iterator[list[tuple[Part, ...]]]:
        """Every way through the card from its jack, against the sound or with it; none for a
        card that does not show its parts."""
        opened: list[Com] = []

        def keep(thing: Com) -> Com:
            opened.append(thing)
            return thing

        def follow(part: Com, before: tuple[Part, ...]) -> list[tuple[Part, ...]]:
            way = (*before, Part(part.number(4, ctypes.c_uint32), _jack(part), part))
            try:
                parts = keep(part.get(onward))
            except ComError:
                return [way]  # the last one
            found = []
            for i in range(parts.number(3, ctypes.c_uint32) if len(way) < _DEEP else 0):
                found += follow(keep(parts.get(4, (ctypes.c_uint32, i))), way)
            return found or [way]

        try:
            found: list[tuple[Part, ...]] = []
            if endpoint is not None:
                with contextlib.suppress(ComError):
                    found = follow(self._jack_of(endpoint, keep), ())
            yield found
        finally:
            while opened:
                opened.pop().release()

    def _jack_of(self, endpoint: str, keep: Callable[[Com], Com]) -> Com:
        """The card's part that the endpoint is connected to."""
        topology = keep(keep(self._find(endpoint)).activate(3, TOPOLOGY))
        connector = keep(topology.get(4, (ctypes.c_uint32, 0)))
        return keep(keep(connector.get(8)).as_(PART))


def _jack(part: Com) -> bool:
    try:
        with part.as_(CONNECTOR) as connector:
            return connector.number(3, ctypes.c_int) in _JACKS
    except ComError:
        return False  # not a connector


def _switch(part: Com, interface: str, slot: int, on: bool) -> None:
    """Turns the part's switch, if it has one."""
    with contextlib.suppress(ComError), part.activate_part(interface) as switch:
        switch.method(slot, _BOOL, ctypes.c_void_p)(int(on), None)


__all__ = ["Part", "WindowsMixer", "side_ways"]
