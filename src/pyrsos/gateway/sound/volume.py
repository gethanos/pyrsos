# SPDX-License-Identifier: AGPL-3.0-or-later
"""A sound card's own volumes, through ALSA's mixer (T7.9; decision 0132).

The levels of a station are the card's volumes, in percent of their range: what the
card plays towards the radio, and what it captures from it. A control that has a
capture volume is an input; one that has only a playback volume is an output. Many
cards can also play their input straight to their output, and set the capture volume
by themselves; both would spoil the modem's sound, so both are switched off whenever
a level is set.
"""

from __future__ import annotations

import contextlib
import ctypes
import ctypes.util
import errno
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cache
from typing import Protocol

from pyrsos.gateway.sound.alsa import AlsaError

_VOID, _LONG, _INT = ctypes.c_void_p, ctypes.c_long, ctypes.c_int
_AUTOMATIC = "auto gain"  # in the name of the switch for automatic capture volume

_BY_WAY: tuple[tuple[str, list[object]], ...] = (
    ("has_{}_volume", [_VOID]),
    ("has_{}_switch", [_VOID]),
    ("get_{}_volume_range", [_VOID, ctypes.POINTER(_LONG), ctypes.POINTER(_LONG)]),
    ("get_{}_volume", [_VOID, _INT, ctypes.POINTER(_LONG)]),
    ("ask_{}_vol_dB", [_VOID, _LONG, ctypes.POINTER(_LONG)]),
    ("set_{}_volume_all", [_VOID, _LONG]),
    ("set_{}_switch_all", [_VOID, _INT]),
)
_FUNCTIONS: dict[str, tuple[type | None, list[object]]] = {
    "snd_strerror": (ctypes.c_char_p, [_INT]),
    "snd_mixer_open": (_INT, [ctypes.POINTER(_VOID), _INT]),
    "snd_mixer_close": (_INT, [_VOID]),
    "snd_mixer_attach": (_INT, [_VOID, ctypes.c_char_p]),
    "snd_mixer_selem_register": (_INT, [_VOID, _VOID, _VOID]),
    "snd_mixer_load": (_INT, [_VOID]),
    "snd_mixer_first_elem": (_VOID, [_VOID]),
    "snd_mixer_elem_next": (_VOID, [_VOID]),
    "snd_mixer_selem_get_name": (ctypes.c_char_p, [_VOID]),
    **{
        "snd_mixer_selem_" + name.format(way): (_INT, arguments)
        for way in ("playback", "capture")
        for name, arguments in _BY_WAY
    },
}


class Mixer(Protocol):
    """The volumes of one card; None or False where the card has no such control."""

    def transmit(self) -> int | None: ...
    def loudness(self) -> tuple[float, ...] | None:
        """In dB, how loud it plays at each percent from 0 to 100; None: it does not say."""

    def receive(self) -> int | None: ...
    def set_transmit(self, percent: int) -> bool: ...
    def set_receive(self, percent: int) -> bool: ...


@cache
def _library() -> ctypes.CDLL:
    path = ctypes.util.find_library("asound")
    if path is None:
        raise AlsaError("ALSA", errno.ENOENT, "the library libasound is not installed")
    lib = ctypes.CDLL(path)
    for name, (result, arguments) in _FUNCTIONS.items():
        function = getattr(lib, name)
        function.restype, function.argtypes = result, arguments
    return lib


def _value(low: int, high: int, percent: int) -> int:
    return low + round((high - low) * percent / 100)


@dataclass(frozen=True, slots=True)
class _Control:
    lib: ctypes.CDLL
    element: int
    name: str

    def has(self, what: str) -> bool:
        return bool(getattr(self.lib, f"snd_mixer_selem_has_{what}")(self.element))

    def _range(self, way: str) -> tuple[int, int]:
        low, high = _LONG(), _LONG()
        read = getattr(self.lib, f"snd_mixer_selem_get_{way}_volume_range")
        read(self.element, ctypes.byref(low), ctypes.byref(high))
        return low.value, high.value

    def volume(self, way: str) -> int | None:
        low, high = self._range(way)
        value = _LONG()
        read = getattr(self.lib, f"snd_mixer_selem_get_{way}_volume")
        if high <= low or read(self.element, 0, ctypes.byref(value)) < 0:
            return None
        return round(100 * (value.value - low) / (high - low))

    def decibels(self, way: str) -> tuple[float, ...] | None:
        low, high = self._range(way)
        ask = getattr(self.lib, f"snd_mixer_selem_ask_{way}_vol_dB")
        found, hundredths = [], _LONG()
        for percent in range(101):
            if ask(self.element, _value(low, high, percent), ctypes.byref(hundredths)) < 0:
                return None
            found.append(hundredths.value / 100)
        return tuple(found) if found[-1] > found[0] else None

    def set_volume(self, way: str, percent: int) -> bool:
        low, high = self._range(way)
        value = _value(low, high, percent)
        write = getattr(self.lib, f"snd_mixer_selem_set_{way}_volume_all")
        return high > low and write(self.element, value) >= 0

    def switch(self, way: str, on: bool) -> None:
        if self.has(f"{way}_switch"):
            getattr(self.lib, f"snd_mixer_selem_set_{way}_switch_all")(self.element, int(on))


class AlsaMixer:
    """The volumes of the card ``name``, such as "hw:1". It is opened anew for each
    call, so that a volume another program has set is seen."""

    def __init__(self, name: str) -> None:
        self.name = name

    @contextlib.contextmanager
    def _controls(self) -> Iterator[list[_Control]]:
        """Raises AlsaError when the card has no mixer that can be opened."""
        lib, handle = _library(), _VOID()

        def check(result: int) -> None:
            if result < 0:
                text = lib.snd_strerror(result).decode()
                raise AlsaError(f"cannot open the volumes of {self.name}", -result, text)

        check(lib.snd_mixer_open(ctypes.byref(handle), 0))
        try:
            check(lib.snd_mixer_attach(handle, self.name.encode()))
            check(lib.snd_mixer_selem_register(handle, None, None))
            check(lib.snd_mixer_load(handle))
            controls = []
            element = lib.snd_mixer_first_elem(handle)
            while element:
                name = lib.snd_mixer_selem_get_name(element).decode(errors="replace")
                controls.append(_Control(lib, element, name))
                element = lib.snd_mixer_elem_next(element)
            yield controls
        finally:
            lib.snd_mixer_close(handle)

    def transmit(self) -> int | None:
        with self._controls() as controls:
            return next((c.volume("playback") for c in controls if _is_output(c)), None)

    def loudness(self) -> tuple[float, ...] | None:
        with self._controls() as controls:
            return next((c.decibels("playback") for c in controls if _is_output(c)), None)

    def receive(self) -> int | None:
        with self._controls() as controls:
            return next((c.volume("capture") for c in controls if _is_input(c)), None)

    def set_transmit(self, percent: int) -> bool:
        with self._controls() as controls:
            done = False
            for control in filter(_is_output, controls):
                done = control.set_volume("playback", percent) or done
                control.switch("playback", True)
            _quiet_input(controls)
            return done

    def set_receive(self, percent: int) -> bool:
        with self._controls() as controls:
            done = False
            for control in filter(_is_input, controls):
                done = control.set_volume("capture", percent) or done
                control.switch("capture", True)
            _quiet_input(controls)
            return done


def _is_input(control: _Control) -> bool:
    return control.has("capture_volume")


def _is_output(control: _Control) -> bool:
    return control.has("playback_volume") and not _is_input(control)


def _quiet_input(controls: list[_Control]) -> None:
    """The input is not played to the output, and its volume is nobody else's."""
    for control in controls:
        if _AUTOMATIC in control.name.lower():
            control.switch("playback", False)
            control.switch("capture", False)
        elif _is_input(control) and control.has("playback_volume"):
            control.set_volume("playback", 0)
            control.switch("playback", False)


__all__ = ["AlsaMixer", "Mixer"]
