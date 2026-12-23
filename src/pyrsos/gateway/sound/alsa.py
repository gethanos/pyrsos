# SPDX-License-Identifier: AGPL-3.0-or-later
"""ALSA's library, as much of it as a modem needs (T7.8; decision 0119).

A device is opened for 16-bit sound in the first of ``CHANNELS`` and ``RATES`` that
it has, with no conversion by ALSA, and never waits: every call returns at once.
A failed call raises ``AlsaError`` with the system's error number.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import errno
from dataclasses import dataclass
from functools import cache

RATES = (48_000, 44_100)
CHANNELS = {"playback": (2, 1), "capture": (1, 2)}
BUFFER_US = 80_000  # sound kept ahead of the card
_S16_LE, _INTERLEAVED, _NONBLOCK = 2, 3, 1
_VOID, _LONG, _INT, _UINT = ctypes.c_void_p, ctypes.c_long, ctypes.c_int, ctypes.c_uint

_FUNCTIONS: dict[str, tuple[type | None, list[object]]] = {
    "snd_strerror": (ctypes.c_char_p, [_INT]),
    "snd_pcm_open": (_INT, [ctypes.POINTER(_VOID), ctypes.c_char_p, _INT, _INT]),
    "snd_pcm_close": (_INT, [_VOID]),
    "snd_pcm_set_params": (_INT, [_VOID, _INT, _INT, _UINT, _UINT, _INT, _UINT]),
    "snd_pcm_prepare": (_INT, [_VOID]),
    "snd_pcm_start": (_INT, [_VOID]),
    "snd_pcm_drop": (_INT, [_VOID]),
    "snd_pcm_avail": (_LONG, [_VOID]),
    "snd_pcm_delay": (_INT, [_VOID, ctypes.POINTER(_LONG)]),
    "snd_pcm_writei": (_LONG, [_VOID, ctypes.c_char_p, ctypes.c_ulong]),
    "snd_pcm_readi": (_LONG, [_VOID, _VOID, ctypes.c_ulong]),
    "snd_pcm_hw_params_malloc": (_INT, [ctypes.POINTER(_VOID)]),
    "snd_pcm_hw_params_free": (None, [_VOID]),
    "snd_pcm_hw_params_any": (_INT, [_VOID, _VOID]),
    "snd_pcm_hw_params_get_channels_min": (_INT, [_VOID, ctypes.POINTER(_UINT)]),
    "snd_pcm_hw_params_get_channels_max": (_INT, [_VOID, ctypes.POINTER(_UINT)]),
    "snd_pcm_hw_params_get_rate_min": (_INT, [_VOID, ctypes.POINTER(_UINT), _VOID]),
    "snd_pcm_hw_params_get_rate_max": (_INT, [_VOID, ctypes.POINTER(_UINT), _VOID]),
    "snd_pcm_hw_params_test_format": (_INT, [_VOID, _VOID, _INT]),
}


class AlsaError(Exception):
    def __init__(self, what: str, code: int, text: str) -> None:
        super().__init__(f"{what}: {text}")
        self.code = code  # errno's number

    @property
    def ran_dry(self) -> bool:
        """The device ran out of sound, or its captured sound was not read in time."""
        return self.code == errno.EPIPE

    @property
    def held(self) -> bool:
        """Another program has the device open."""
        return self.code == errno.EBUSY


class UnusableDevice(Exception):
    """The device has no format that a modem can use."""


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


@dataclass(frozen=True, slots=True)
class Format:
    channels: int
    rate: int


class Pcm:
    """One direction of a sound device."""

    def __init__(self, name: str, direction: str) -> None:
        """Opens ``name``, such as "hw:1,0". Raises AlsaError when it cannot be
        opened, UnusableDevice when it has no usable format."""
        self._lib = _library()
        self.name = name
        self.direction = direction
        self._pcm = _VOID()
        stream = 0 if direction == "playback" else 1
        self._check(
            f"cannot open {name} for {direction}",
            self._lib.snd_pcm_open(ctypes.byref(self._pcm), name.encode(), stream, _NONBLOCK),
        )
        try:
            self.format = self._configured()
        except BaseException:
            self.close()
            raise

    def _configured(self) -> Format:
        for rate in RATES:
            for channels in CHANNELS[self.direction]:
                result = self._lib.snd_pcm_set_params(
                    self._pcm, _S16_LE, _INTERLEAVED, channels, rate, 0, BUFFER_US
                )
                if result == 0:
                    return Format(channels, rate)
                if -result != errno.EINVAL:
                    self._check(f"cannot set up {self.name} for {self.direction}", result)
        raise UnusableDevice(
            f"{self.name} cannot be used for {self.direction}: a modem needs 16-bit sound with one"
            f" or two channels at 48 or 44.1 kHz, and it offers {self._offers()}"
        )

    def _offers(self) -> str:
        lib, params, number = self._lib, _VOID(), _UINT()
        lib.snd_pcm_hw_params_malloc(ctypes.byref(params))
        try:
            lib.snd_pcm_hw_params_any(self._pcm, params)

            def read(what: str, *more: object) -> int:
                getattr(lib, f"snd_pcm_hw_params_get_{what}")(params, ctypes.byref(number), *more)
                return number.value

            channels = read("channels_min"), read("channels_max")
            rates = read("rate_min", None), read("rate_max", None)
            sixteen = lib.snd_pcm_hw_params_test_format(self._pcm, params, _S16_LE) == 0
        finally:
            lib.snd_pcm_hw_params_free(params)
        return (
            f"{channels[0]} to {channels[1]} channels at {rates[0]} to {rates[1]} Hz,"
            f" {'with' if sixteen else 'without'} 16-bit sound"
        )

    def _check(self, what: str, result: int) -> int:
        if result < 0:
            raise AlsaError(what, -result, self._lib.snd_strerror(result).decode())
        return result

    def prepare(self) -> None:
        """Ready to start again, after ``drop`` or after it ran dry."""
        self._check(f"{self.name}: prepare", self._lib.snd_pcm_prepare(self._pcm))

    def start(self) -> None:
        """Capture starts here; playback by itself once its buffer is full."""
        self._check(f"{self.name}: start", self._lib.snd_pcm_start(self._pcm))

    def drop(self) -> None:
        """Stops at once; what was not played yet is thrown away."""
        self._check(f"{self.name}: drop", self._lib.snd_pcm_drop(self._pcm))

    def available(self) -> int:
        """Frames that can be written, or read, now."""
        what = f"{self.name}: {self.direction}"
        return self._check(what, self._lib.snd_pcm_avail(self._pcm))

    def delay(self) -> int:
        """Playback: frames written and not yet played. Capture: captured, not read."""
        frames = _LONG()
        self._check(f"{self.name}: delay", self._lib.snd_pcm_delay(self._pcm, ctypes.byref(frames)))
        return frames.value

    def write(self, sound: bytes) -> int:
        """Returns how many frames were taken."""
        result = self._lib.snd_pcm_writei(self._pcm, sound, len(sound) // self._frame)
        return 0 if result == -errno.EAGAIN else self._check(f"{self.name}: write", result)

    def read(self, frames: int) -> bytes:
        buffer = ctypes.create_string_buffer(frames * self._frame)
        result = self._lib.snd_pcm_readi(self._pcm, buffer, frames)
        if result == -errno.EAGAIN:
            return b""
        return buffer.raw[: self._check(f"{self.name}: read", result) * self._frame]

    @property
    def _frame(self) -> int:
        return 2 * self.format.channels

    def close(self) -> None:
        if self._pcm:
            self._lib.snd_pcm_close(self._pcm)
            self._pcm = _VOID()


__all__ = ["AlsaError", "BUFFER_US", "Format", "Pcm", "UnusableDevice"]
