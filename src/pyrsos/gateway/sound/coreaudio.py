# SPDX-License-Identifier: AGPL-3.0-or-later
"""One direction of a sound card on macOS, through CoreAudio (decision 0183).

Everything in CoreAudio is an object with a number, and has properties: ``CoreAudio`` reads
and sets them. A card is opened with the format that macOS gives every program, 32-bit
floating point, at the first of ``RATES`` that the card takes. What plays is taken for the
gateway alone ("hog mode"), so that no sound of macOS or of another program reaches the
radio, and the card's rate stays as it was set.

CoreAudio asks for sound on a thread of its own that may not wait. A small library moves the
sound there, between CoreAudio and a ring that this side fills or empties
(``native/sound/cycle.c``). Where a burst is follows from the times that macOS gives with
each piece of sound, and from the delay that the card's driver tells.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import platform
import sys
import threading
import time
from collections import Counter, deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from pyrsos.gateway.sound.stream import BUFFER_US, RATES, Format, SoundError, UnusableDevice

# What was captured waits longer, so that nothing is lost while the thread is held up.
BUFFERS_US = {"playback": BUFFER_US, "capture": 200_000}
CYCLE = 512  # frames that CoreAudio moves at a time, where the card takes that
RATE_S = 2.0  # how long a card may take to change its rate
LOOK_S = 0.5  # how often the card is asked whether it is still there

COREAUDIO = "coreaudio:"  # a device by its UID, in the station file
INTERFACE = 2  # of the library's functions, native/sound/cycle.c
SHIPPED = Path(__file__).with_name("lib")
_FRAMEWORKS = "/System/Library/Frameworks"

U32, F32, F64, Pid = ctypes.c_uint32, ctypes.c_float, ctypes.c_double, ctypes.c_int32


def code(text: str) -> int:
    """CoreAudio's names for things are numbers made of four letters."""
    return int.from_bytes(text.encode("ascii"), "big")


SYSTEM = 1  # the object that holds the others
ANY, INPUT, OUTPUT, THROUGH = (code(name) for name in ("glob", "inpt", "outp", "ptru"))
SCOPES = {"playback": OUTPUT, "capture": INPUT}
_USB, _PCM, _FLOAT = code("usb "), code("lpcm"), 1
_NOBODY = -1  # has the card for itself
_NOT_ASKED, _REFUSED = 0, (1, 2)  # the microphone; refused: on this Mac, or by its user

_HELD, _RAN_DRY, _GONE, _CHANGED = code("!hog"), 0, 1, 2
_TEXTS = {
    _RAN_DRY: "it ran out of sound, or some was lost: the computer was held up",
    _GONE: "it was removed",
    _CHANGED: "another program changed its rate",
    _HELD: "another program uses it",
    code("!obj"): "it was removed",
    code("!dev"): "it was removed",
    code("stop"): "macOS' audio service does not run",
    code("nope"): "macOS does not allow it",
}


class CoreAudioError(SoundError):
    def __init__(self, what: str, status: int) -> None:
        status &= 0xFFFF_FFFF
        letters = status.to_bytes(4, "big")
        shown = f"'{letters.decode('ascii')}'" if all(32 <= b < 127 for b in letters) else status
        super().__init__(f"{what}: {_TEXTS.get(status, f'macOS error {shown}')}")
        self.code = status
        self.ran_dry = status == _RAN_DRY
        self.held = status == _HELD


def _not_allowed(name: str) -> str:
    return (
        f"macOS does not let this program hear the sound card {name}: in System Settings, Privacy"
        " & Security, Microphone, allow the program that Pyrsos was started from"
    )


class Address(ctypes.Structure):
    """Which property of an object: its name, for which direction, and of which channel."""

    _fields_ = [("name", U32), ("scope", U32), ("channel", U32)]


class Range(ctypes.Structure):
    _fields_ = [("low", F64), ("high", F64)]


class SoundFormat(ctypes.Structure):
    """AudioStreamBasicDescription."""

    _fields_ = [
        ("rate", F64),
        ("kind", U32),
        ("flags", U32),
        ("bytes_a_packet", U32),
        ("frames_a_packet", U32),
        ("bytes_a_frame", U32),
        ("channels", U32),
        ("bits", U32),
        ("reserved", U32),
    ]


@dataclass(frozen=True, slots=True)
class AudioDevice:
    object: int
    uid: str  # the same whenever the card is in the same place, or has a serial number
    name: str
    usb: bool
    capture: bool
    playback: bool


class CoreAudio:
    """CoreAudio's calls, and the two others that a stream needs of macOS."""

    def __init__(self, audio: Any, text: Any, microphone: Callable[[], int]) -> None:
        pointer, where = ctypes.c_void_p, ctypes.POINTER(Address)
        calls: dict[str, tuple[Any, list[Any]]] = {
            "AudioObjectHasProperty": (ctypes.c_ubyte, [U32, where]),
            "AudioObjectIsPropertySettable": (Pid, [U32, where, pointer]),
            "AudioObjectGetPropertyDataSize": (Pid, [U32, where, U32, pointer, pointer]),
            "AudioObjectGetPropertyData": (Pid, [U32, where, U32, pointer, pointer, pointer]),
            "AudioObjectSetPropertyData": (Pid, [U32, where, U32, pointer, U32, pointer]),
            "AudioDeviceCreateIOProcID": (Pid, [U32, pointer, pointer, pointer]),
            "AudioDeviceDestroyIOProcID": (Pid, [U32, pointer]),
            "AudioDeviceStart": (Pid, [U32, pointer]),
            "AudioDeviceStop": (Pid, [U32, pointer]),
            "AudioGetCurrentHostTime": (ctypes.c_uint64, []),
            "AudioGetHostClockFrequency": (F64, []),
        }
        for name, (result, arguments) in calls.items():
            function = getattr(audio, name)
            function.restype, function.argtypes = result, arguments
        text.CFStringGetCString.restype = ctypes.c_ubyte
        text.CFStringGetCString.argtypes = [pointer, pointer, ctypes.c_long, U32]
        text.CFRelease.restype, text.CFRelease.argtypes = None, [pointer]
        self.audio, self._text = audio, text
        self._taken: Counter[int] = Counter()  # the streams that hold each card for the gateway
        self._taking = threading.Lock()
        self.microphone = microphone  # whether macOS lets this program hear
        self.ticks = float(audio.AudioGetHostClockFrequency())  # of its clock, in a second
        # CoreAudio hears of cards that come and go on the run loop of the main thread, which
        # Python does not have. With none it uses a thread of its own.
        with contextlib.suppress(CoreAudioError):
            self.set(SYSTEM, "rnlp", ctypes.c_void_p())

    def now(self) -> int:
        return int(self.audio.AudioGetCurrentHostTime())

    def call(self, what: str, name: str, *arguments: Any) -> None:
        status = getattr(self.audio, name)(*arguments)
        if status:
            raise CoreAudioError(what, status)

    # ------------------------------------------------------------- properties

    def has(self, thing: int, name: str, scope: int = ANY, channel: int = 0) -> bool:
        where = Address(code(name), scope, channel)
        return bool(self.audio.AudioObjectHasProperty(thing, ctypes.byref(where)))

    def can_set(self, thing: int, name: str, scope: int = ANY, channel: int = 0) -> bool:
        if not self.has(thing, name, scope, channel):
            return False
        where, can = Address(code(name), scope, channel), ctypes.c_ubyte()
        ask = self.audio.AudioObjectIsPropertySettable
        return not ask(thing, ctypes.byref(where), ctypes.byref(can)) and bool(can.value)

    def every(
        self, thing: int, name: str, kind: Any = U32, scope: int = ANY, channel: int = 0
    ) -> list[Any]:
        where, size = Address(code(name), scope, channel), U32()
        self.call(
            name,
            "AudioObjectGetPropertyDataSize",
            *(thing, ctypes.byref(where), 0, None, ctypes.byref(size)),
        )
        found = (kind * (size.value // ctypes.sizeof(kind)))()
        self.call(
            name,
            "AudioObjectGetPropertyData",
            *(thing, ctypes.byref(where), 0, None, ctypes.byref(size), found),
        )
        return list(found[: size.value // ctypes.sizeof(kind)])

    def get(
        self, thing: int, name: str, kind: Any = U32, scope: int = ANY, channel: int = 0
    ) -> Any:
        found = self.every(thing, name, kind, scope, channel)
        if not found:
            raise CoreAudioError(name, code("!siz"))
        return found[0]

    def set(self, thing: int, name: str, value: Any, scope: int = ANY, channel: int = 0) -> None:
        where = Address(code(name), scope, channel)
        self.call(
            name,
            "AudioObjectSetPropertyData",
            *(thing, ctypes.byref(where), 0, None, ctypes.sizeof(value), ctypes.byref(value)),
        )

    def text(self, thing: int, name: str) -> str:
        string = self.get(thing, name, ctypes.c_void_p)
        if not string:
            return ""
        try:
            room = ctypes.create_string_buffer(1024)
            utf_8 = 0x0800_0100
            good = self._text.CFStringGetCString(string, room, len(room), utf_8)
            return room.value.decode(errors="replace").strip() if good else ""
        finally:
            self._text.CFRelease(string)

    # ---------------------------------------------------------------- devices

    def devices(self) -> tuple[AudioDevice, ...]:
        """Every device that plays or captures. One that goes meanwhile is left out."""
        found = []
        for thing in self.every(SYSTEM, "dev#"):
            with contextlib.suppress(CoreAudioError):
                found.append(
                    AudioDevice(
                        thing,
                        self.text(thing, "uid "),
                        self.text(thing, "lnam"),
                        self.has(thing, "tran") and self.get(thing, "tran") == _USB,
                        *(bool(self.every(thing, "stm#", scope=s)) for s in (INPUT, OUTPUT)),
                    )
                )
        return tuple(d for d in found if d.capture or d.playback)

    def device(self, uid: str, title: str) -> int:
        for each in self.devices():
            if each.uid == uid:
                return each.object
        raise CoreAudioError(f"cannot open {title}", _GONE)

    def holder(self, device: int) -> int | None:
        """The process that has the card for itself, unless it is this one."""
        who: int = self.get(device, "oink", Pid) if self.has(device, "oink") else _NOBODY
        return None if who in (_NOBODY, os.getpid()) else who

    def take(self, device: int) -> None:
        """The card for the gateway alone, until every stream that took it gave it back."""
        with self._taking:
            # Setting it again would give the card back: it only changes between nobody and us.
            if self.get(device, "oink", Pid) == _NOBODY:
                self.set(device, "oink", Pid(os.getpid()))
            if self.get(device, "oink", Pid) != os.getpid():
                raise CoreAudioError("hog mode", _HELD)
            self._taken[device] += 1

    def give_back(self, device: int) -> None:
        with self._taking, contextlib.suppress(CoreAudioError):  # the card is gone
            self._taken[device] -= 1
            if not self._taken[device] and self.get(device, "oink", Pid) == os.getpid():
                self.set(device, "oink", Pid(_NOBODY))


def _microphone() -> int:
    """What macOS says of this program and the microphone: 0 not asked yet, 3 allowed."""
    objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
    video = ctypes.CDLL(f"{_FRAMEWORKS}/AVFoundation.framework/AVFoundation")
    pointer = ctypes.c_void_p
    for name in ("objc_getClass", "sel_registerName"):
        getattr(objc, name).restype, getattr(objc, name).argtypes = pointer, [ctypes.c_char_p]
    ask = ctypes.CFUNCTYPE(ctypes.c_long, pointer, pointer, pointer)(("objc_msgSend", objc))
    device = objc.objc_getClass(b"AVCaptureDevice")
    status = objc.sel_registerName(b"authorizationStatusForMediaType:")
    return int(ask(device, status, pointer.in_dll(video, "AVMediaTypeAudio")))


@cache
def system() -> CoreAudio:
    if sys.platform != "darwin":
        raise CoreAudioError("CoreAudio", code("stop"))
    return CoreAudio(
        ctypes.CDLL(f"{_FRAMEWORKS}/CoreAudio.framework/CoreAudio"),
        ctypes.CDLL(f"{_FRAMEWORKS}/CoreFoundation.framework/CoreFoundation"),
        _microphone,
    )


# ----------------------------------------------------------------------- the ring


def library_path() -> Path:
    return SHIPPED / f"pyrsos-sound-{sys.platform}-{platform.machine()}.dylib"


@cache
def library(path: Path) -> Any:
    """Raises SoundError where there is none for this computer."""
    ring, number, long = ctypes.c_void_p, U32, ctypes.c_uint64
    calls: dict[str, tuple[Any, list[Any]]] = {
        "bytes": (long, [number]),
        "make": (None, [ring, number, ctypes.c_int]),
        "waiting": (number, [ring]),
        "room": (number, [ring]),
        "go": (None, [ring, ctypes.c_int]),
        "going": (ctypes.c_int, [ring]),
        "dry": (ctypes.c_int, [ring]),
        "drop": (None, [ring]),
        "write": (number, [ring, ctypes.c_char_p, number]),
        "read": (number, [ring, ctypes.c_void_p, number]),
        "place": (ctypes.c_int, [ring, ctypes.c_void_p, ctypes.c_void_p]),
        "written": (long, [ring]),
        "taken": (long, [ring]),
    }
    try:
        lib = ctypes.CDLL(str(path))
        for name, (result, arguments) in calls.items():
            function = getattr(lib, f"pyrsos_sound_{name}")
            function.restype, function.argtypes = result, arguments
        if lib.pyrsos_sound_interface() != INTERFACE:
            raise AttributeError("another version")
    except (OSError, AttributeError) as e:
        raise SoundError(f"Pyrsos has no sound for this computer: {path}: {e}") from e
    return lib


class Ring:
    """The sound between the two threads; ``native/sound/cycle.c`` says what each call does."""

    def __init__(self, lib: Any, frames: int, plays: bool) -> None:
        self._lib, self.size = lib, frames
        self.memory = ctypes.create_string_buffer(lib.pyrsos_sound_bytes(frames) + 8)
        start = ctypes.addressof(self.memory)
        self.address = start + -start % 8
        self.cycle = ctypes.cast(lib.pyrsos_sound_cycle, ctypes.c_void_p)
        lib.pyrsos_sound_make(self.address, frames, int(plays))

    def ask(self, name: str, *arguments: Any) -> int:
        answer = getattr(self._lib, f"pyrsos_sound_{name}")(self.address, *arguments)
        return 0 if answer is None else int(answer)

    def place(self) -> tuple[int, int] | None:
        """The first frame of the card's last cycle, and the time it is for."""
        frame, host = ctypes.c_uint64(), ctypes.c_uint64()
        known = self.ask("place", ctypes.byref(frame), ctypes.byref(host))
        return (frame.value, host.value) if known else None


# The card's thread may still be in a cycle when its stream is closed, so that the memory of
# the last few is kept.
_closed: deque[Ring] = deque(maxlen=8)


class MacStream:
    drop_waits = False

    def __init__(
        self,
        uid: str,
        direction: str,
        title: str | None = None,
        on: CoreAudio | None = None,
        lib: Any = None,
    ) -> None:
        """Opens the device ``uid``. Raises CoreAudioError when it cannot be opened,
        UnusableDevice when it has no usable format."""
        self.name, self.direction = title or uid, direction
        self._on = on or system()
        lib = lib or library(library_path())
        self._scope = SCOPES[direction]
        self._device = self._on.device(uid, self.name)
        self._alone = False  # this stream plays, and took the card for the gateway
        self._proc = ctypes.c_void_p()
        self._ring: Ring | None = None
        self._looked = 0.0
        self._asking = False  # macOS asks the operator now whether the gateway may hear
        try:
            with self._saying("open"):
                self._take()
                self.format = Format(1, self._rate())
                self._begin(lib)
        except BaseException:
            self.close()
            raise

    @contextlib.contextmanager
    def _saying(self, what: str) -> Iterator[None]:
        """A failed call is told with the card's name, not with that of a property."""
        try:
            yield
        except CoreAudioError as e:
            raise CoreAudioError(f"cannot {what} {self.name} for {self.direction}", e.code) from e

    def _take(self) -> None:
        on, device = self._on, self._device
        if self.direction == "capture":
            answer = on.microphone()
            if answer in _REFUSED:
                raise UnusableDevice(_not_allowed(self.name))
            self._asking = answer == _NOT_ASKED
        if on.holder(device) is not None:
            raise CoreAudioError("hog mode", _HELD)
        if self.direction == "playback":
            if not on.has(device, "oink"):
                raise UnusableDevice(
                    f"{self.name} cannot be used for playback: macOS cannot keep it for one"
                    " program, so that other programs' sound could go on the air"
                )
            on.take(device)
            self._alone = True

    def _rate(self) -> int:
        on, device = self._on, self._device
        offered = on.every(device, "nsr#", Range)
        for rate in RATES:
            if any(r.low <= rate <= r.high for r in offered):
                break
        else:
            raise UnusableDevice(
                f"{self.name} cannot be used for {self.direction}: a modem needs 48 or 44.1 kHz,"
                " and it offers neither"
            )
        if on.get(device, "nsrt", F64) != rate:
            on.set(device, "nsrt", F64(rate))
            until = time.perf_counter() + RATE_S  # it changes some time after the call
            while on.get(device, "nsrt", F64) != rate:
                if time.perf_counter() > until:
                    raise CoreAudioError("rate", _CHANGED)
                time.sleep(0.01)
        for stream in on.every(device, "stm#", scope=self._scope):
            form = on.get(stream, "sfmt", SoundFormat)
            if (form.kind, form.flags & _FLOAT, form.bits) != (_PCM, _FLOAT, 32):
                raise UnusableDevice(
                    f"{self.name} cannot be used for {self.direction}: macOS does not give its"
                    " sound in the usual format"
                )
        return rate

    def _begin(self, lib: Any) -> None:
        on, device, rate = self._on, self._device, self.format.rate
        if on.can_set(device, "fsiz"):
            sizes = on.get(device, "fsz#", Range)
            with contextlib.suppress(CoreAudioError):  # then it is as it was
                on.set(device, "fsiz", U32(int(min(max(CYCLE, sizes.low), sizes.high))))
        cycle = on.get(device, "fsiz")
        self._latency = self._delay_of(device) + sum(
            self._delay_of(s, ANY) for s in on.every(device, "stm#", scope=self._scope)[:1]
        )
        frames = max(BUFFERS_US[self.direction] * rate // 1_000_000, 3 * cycle)
        ring = Ring(lib, frames, self.direction == "playback")
        on.call(
            "sound",
            "AudioDeviceCreateIOProcID",
            *(device, ring.cycle, ring.address, ctypes.byref(self._proc)),
        )
        self._ring = ring
        on.call("sound", "AudioDeviceStart", device, self._proc)

    def _delay_of(self, thing: int, scope: int | None = None) -> int:
        scope = self._scope if scope is None else scope
        return self._on.get(thing, "ltnc", U32, scope) if self._on.has(thing, "ltnc", scope) else 0

    def _sound(self) -> Ring:
        if self._ring is None:
            raise CoreAudioError(self.name, _GONE)
        return self._ring

    def _look(self) -> None:
        """Now and then: whether the card is there, and as it was opened."""
        now = time.perf_counter()
        if now - self._looked < LOOK_S:
            return
        self._looked = now
        on, device = self._on, self._device
        try:
            there = on.get(device, "livn")
            same = on.get(device, "nsrt", F64) == self.format.rate
        except CoreAudioError:
            there, same = 0, True
        if not there:
            raise CoreAudioError(f"{self.name}: {self.direction}", _GONE)
        if not same:
            raise CoreAudioError(f"{self.name}: {self.direction}", _CHANGED)
        if self._asking:  # until he answers, and if he refuses, it hears silence
            answer = on.microphone()
            if answer in _REFUSED:
                raise SoundError(_not_allowed(self.name))
            self._asking = answer == _NOT_ASKED

    # ------------------------------------------------------------------ Stream

    def prepare(self) -> None:
        self._sound().ask("drop")

    def start(self) -> None:
        self._sound().ask("go", 1)

    def drop(self) -> None:
        """What CoreAudio took already, a cycle or two, is still played."""
        self._sound().ask("drop")

    def available(self) -> int:
        self._look()
        ring = self._sound()
        if ring.ask("dry"):
            raise CoreAudioError(f"{self.name}: {self.direction}", _RAN_DRY)
        return ring.ask("room" if self.direction == "playback" else "waiting")

    def delay(self) -> int:
        ring = self._sound()
        written, taken = ring.ask("written"), ring.ask("taken")
        place = ring.place()
        if place is None:
            return written - taken
        frame, host = place
        at_card = frame + int((self._on.now() - host) * self.format.rate / self._on.ticks)
        if self.direction == "playback":
            return max(0, written - min(at_card - self._latency, taken))
        return max(0, at_card + self._latency - taken)

    def write(self, sound: bytes) -> int:
        ring = self._sound()
        frames = ring.ask("write", sound, len(sound) // 2)
        if not ring.ask("going") and not ring.ask("dry") and ring.ask("waiting") >= ring.size:
            self.start()
        return frames

    def read(self, frames: int) -> bytes:
        sound = ctypes.create_string_buffer(2 * max(1, frames))
        taken = self._sound().ask("read", sound, frames)
        return sound.raw[: 2 * taken]

    def close(self) -> None:
        on, device = self._on, self._device
        if self._ring is not None:
            _closed.append(self._ring)
            self._ring = None
        if self._proc:
            on.audio.AudioDeviceStop(device, self._proc)  # a card that is gone refuses
            on.audio.AudioDeviceDestroyIOProcID(device, self._proc)
            self._proc = ctypes.c_void_p()
        if self._alone:
            self._alone = False
            on.give_back(device)


__all__ = [
    "COREAUDIO",
    "AudioDevice",
    "CoreAudio",
    "CoreAudioError",
    "MacStream",
    "library",
    "system",
]
