# SPDX-License-Identifier: AGPL-3.0-or-later
"""One direction of a sound card on Windows, through WASAPI (decision 0154).

The card is opened in exclusive mode: no other program plays through it meanwhile, so
that no sound but the modem's reaches the radio, and Windows changes neither the sound
nor its rate. It is opened for 16-bit sound in the first of ``CHANNELS`` and ``RATES`` that
it takes. No call waits but the one that stops the card.

Windows keeps two numbers. The padding is what is in the buffer; the clock says how much
the card has played since the stream was reset, and where a burst is follows from that.
Neither tells for sure that playback ran dry: a driver may go round its buffer and
report sound that was played already. So the time tells, too: sound that lasts until then
cannot be there after it.
"""

from __future__ import annotations

import contextlib
import ctypes
import time
from collections.abc import Callable
from typing import Any

from pyrsos.gateway.sound.com import Com, ComError, Guid, device
from pyrsos.gateway.sound.stream import (
    BUFFER_US,
    CHANNELS,
    RATES,
    Format,
    SoundError,
    UnusableDevice,
)

CLIENT = "1CB9AD4C-DBFA-4C32-B178-C2F568A703B2"
RENDER = "F294ACFC-3146-4483-A7BF-ADDCA7C260E2"
CAPTURE = "C8ADBD64-E71E-48A0-A4DE-185C395CD317"
CLOCK = "CD63314F-3FBA-4A1B-812C-EF96358728E7"
_PCM = "00000001-0000-0010-8000-00AA00389B71"

# What was captured waits longer, so that nothing is lost while the card is stopped.
BUFFERS_US = {"playback": BUFFER_US, "capture": 200_000}

_EXCLUSIVE = 1
_SILENT = 2  # a captured piece that is to be read as silence
_UNSUPPORTED, _IN_USE, _NOT_ALIGNED = 0x88890008, 0x8889000A, 0x88890019
_RAN_DRY = 0
_TEXTS = {
    0x80004005: "it does not answer; it may have been removed",
    0x80070005: "Windows does not let programs use it. In the privacy settings for the microphone,"
    " allow desktop apps to use it",
    0x80070490: "it is not there",
    0x88890004: "it was removed, or its settings were changed",
    0x8889000E: "Windows does not let a program have it for itself. In its properties, Advanced,"
    " allow applications to take exclusive control",
    0x88890010: "Windows' audio service does not run",
    0x88890026: "it was removed, or its settings were changed",
    _IN_USE: "another program uses it",
    _RAN_DRY: "it ran out of sound, or was not read in time",
}


class WasapiError(SoundError):
    def __init__(self, what: str, code: int) -> None:
        super().__init__(f"{what}: {_TEXTS.get(code, f'Windows error 0x{code:08X}')}")
        self.code = code
        self.ran_dry = code == _RAN_DRY
        self.held = code == _IN_USE


class Wave(ctypes.Structure):
    """WAVEFORMATEXTENSIBLE, whose first part some drivers take alone and some do not."""

    _layout_ = "ms"  # Python 3.14 and later ask for it beside _pack_
    _pack_ = 1
    _fields_ = [
        ("tag", ctypes.c_uint16),
        ("channels", ctypes.c_uint16),
        ("rate", ctypes.c_uint32),
        ("bytes_a_second", ctypes.c_uint32),
        ("frame", ctypes.c_uint16),
        ("bits", ctypes.c_uint16),
        ("more", ctypes.c_uint16),
        ("valid_bits", ctypes.c_uint16),
        ("speakers", ctypes.c_uint32),
        ("kind", Guid),
    ]


def waves(wanted: Format) -> tuple[Wave, Wave]:
    frame, rate = 2 * wanted.channels, wanted.rate
    speakers = 0x4 if wanted.channels == 1 else 0x3
    return tuple(  # type: ignore[return-value]
        Wave(tag, wanted.channels, rate, rate * frame, frame, 16, more, 16, speakers, Guid(_PCM))
        for tag, more in ((1, 0), (0xFFFE, 22))
    )


class WasapiStream:
    drop_waits = True  # measured with a USB card: 84 ms

    def __init__(
        self,
        endpoint: str,
        direction: str,
        title: str | None = None,
        find: Callable[[str], Com] = device,
    ) -> None:
        """Opens the device with the ID ``endpoint``. Raises WasapiError when it cannot be
        opened, UnusableDevice when it has no usable format."""
        self.name = title or endpoint
        self.direction = direction
        self._objects: list[Com] = []
        self._written = 0  # frames since the last reset
        self._going = False
        self._lasts_until = 0.0  # what was written, in seconds of ``time.perf_counter``
        try:
            self._device = self._keep(find(endpoint))
            self.format = self._configured()
            self._bind()
        except ComError as e:
            self.close()
            raise WasapiError(f"cannot open {self.name} for {direction}", e.code) from None
        except BaseException:
            self.close()
            raise

    def _keep(self, thing: Com) -> Com:
        self._objects.append(thing)
        return thing

    def _configured(self) -> Format:
        self._client = self._keep(self._device.activate(3, CLIENT))
        takes = self._client.method(
            7, ctypes.c_int, ctypes.POINTER(Wave), ctypes.POINTER(ctypes.c_void_p)
        )
        for rate in RATES:
            for channels in CHANNELS[self.direction]:
                for wave in waves(Format(channels, rate)):
                    try:
                        takes(_EXCLUSIVE, ctypes.byref(wave), None)
                    except ComError as e:
                        if e.code != _UNSUPPORTED:
                            raise
                        continue
                    self._initialize(wave)
                    return Format(channels, rate)
        raise UnusableDevice(
            f"{self.name} cannot be used for {self.direction}: a modem needs 16-bit sound with one"
            " or two channels at 48 or 44.1 kHz, and it offers none of these"
        )

    def _initialize(self, wave: Wave) -> None:
        usual = ctypes.c_int64()
        self._client.method(9, ctypes.POINTER(ctypes.c_int64), ctypes.c_void_p)(
            ctypes.byref(usual), None
        )
        length = BUFFERS_US[self.direction] * 10  # in units of 100 ns
        for last in (False, True):
            start = self._client.method(
                3,
                ctypes.c_int,
                ctypes.c_uint32,
                ctypes.c_int64,
                ctypes.c_int64,
                ctypes.POINTER(Wave),
                ctypes.c_void_p,
            )
            try:
                start(_EXCLUSIVE, 0, length, usual.value, ctypes.byref(wave), None)
                return
            except ComError as e:
                if e.code != _NOT_ALIGNED or last:
                    raise
            # The card wants its buffer in steps of its own, and says the next one.
            frames = self._client.number(4, ctypes.c_uint32)
            length = round(10_000_000 * frames / wave.rate)
            self._objects.remove(self._client)
            self._client.release()
            self._client = self._keep(self._device.activate(3, CLIENT))

    def _bind(self) -> None:
        client, number = self._client, ctypes.c_uint32
        self._size: int = client.number(4, number)
        self._padding: Callable[[], int] = lambda: int(client.number(6, number))
        self._start, self._stop, self._reset = (client.method(slot) for slot in (10, 11, 12))
        where = ctypes.POINTER(ctypes.c_void_p)
        if self.direction == "playback":
            render = self._keep(client.service(14, RENDER))
            self._room = render.method(3, number, where)
            self._give = render.method(4, number, number)
            clock = self._keep(client.service(14, CLOCK))
            self._units: int = clock.number(3, ctypes.c_uint64)  # a second
            self._place = clock.method(4, ctypes.POINTER(ctypes.c_uint64), ctypes.c_void_p)
        else:
            capture = self._keep(client.service(14, CAPTURE))
            to_number = ctypes.POINTER(number)
            self._piece = capture.method(
                3, where, to_number, to_number, ctypes.c_void_p, ctypes.c_void_p
            )
            self._free = capture.method(4, number)

    def _call(self, what: str, call: Callable[..., int], *arguments: Any) -> int:
        try:
            return call(*arguments)
        except ComError as e:
            raise WasapiError(f"{self.name}: {what}", e.code) from None

    # ------------------------------------------------------------------ Stream

    def prepare(self) -> None:
        if self.direction == "capture" and self._going:
            # It was not read in time. Stopping it would hold up playback too, until that ran
            # dry: what is in the buffer is let go, and the card goes on.
            self.read(self._size)
            return
        self.drop()
        self._call("prepare", self._reset)
        self._written = 0

    def start(self) -> None:
        if not self._going:
            self._call("start", self._start)
            self._going = True

    def drop(self) -> None:
        self._going = False
        self._call("drop", self._stop)

    def available(self) -> int:
        waiting = self._call(self.direction, self._padding)
        if self.direction == "playback":
            if waiting == 0:
                self._lasts_until = 0.0
            self._still_playing()
            return self._size - waiting
        if waiting >= self._size:
            raise WasapiError(f"{self.name}: capture", _RAN_DRY)
        return waiting

    def _still_playing(self) -> None:
        if self._going and time.perf_counter() >= self._lasts_until:
            raise WasapiError(f"{self.name}: playback", _RAN_DRY)

    def delay(self) -> int:
        if self.direction == "capture":
            return self._call("delay", self._padding)
        place = ctypes.c_uint64()
        self._call("delay", self._place, ctypes.byref(place), None)
        return max(0, self._written - place.value * self.format.rate // self._units)

    def write(self, sound: bytes) -> int:
        frames, room = len(sound) // self._frame, ctypes.c_void_p()
        self._call("write", self._room, frames, ctypes.byref(room))
        ctypes.memmove(room, sound, len(sound))
        self._call("write", self._give, frames, 0)
        self._still_playing()  # the thread may have been held up since it was asked
        self._written += frames
        if not self._going and self._call("write", self._padding) >= self._size:
            self.start()
        self._lasts_until = time.perf_counter() + self.delay() / self.format.rate
        return frames

    def read(self, frames: int) -> bytes:
        """At least ``frames``, as they were captured by then, or fewer if there are none
        left: Windows gives whole pieces."""
        sound = []
        while frames > 0:
            piece, size, flags = ctypes.c_void_p(), ctypes.c_uint32(), ctypes.c_uint32()
            self._call(
                "read",
                self._piece,
                ctypes.byref(piece),
                ctypes.byref(size),
                ctypes.byref(flags),
                None,
                None,
            )
            if not size.value:
                break
            length = size.value * self._frame
            silent = flags.value & _SILENT or not piece.value
            sound.append(bytes(length) if silent else ctypes.string_at(piece, length))
            self._call("read", self._free, size.value)
            frames -= size.value
        return b"".join(sound)

    @property
    def _frame(self) -> int:
        return 2 * self.format.channels

    def close(self) -> None:
        if self._going:
            self._going = False
            with contextlib.suppress(ComError):  # the card is gone
                self._stop()
        while self._objects:
            self._objects.pop().release()


__all__ = ["WasapiError", "WasapiStream"]
