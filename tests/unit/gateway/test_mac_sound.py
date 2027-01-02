# SPDX-License-Identifier: AGPL-3.0-or-later
"""The sound card on macOS (decision 0183). CoreAudio is made up here from C functions, as
macOS has them, so the tests run on Linux too, with the real part of the sound that is in C.
``tests/sim/test_sound_on_a_mac.py`` uses CoreAudio itself."""

import asyncio
import ctypes
import math
import os
import shutil
import subprocess
import sys
from array import array
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from pyrsos.gateway.devices import DeviceRef
from pyrsos.gateway.radio import discovery, mac
from pyrsos.gateway.radio.discovery import UsbDevice
from pyrsos.gateway.sound import cards, coreaudio
from pyrsos.gateway.sound.coreaudio import (
    ANY,
    F32,
    F64,
    INPUT,
    OUTPUT,
    THROUGH,
    U32,
    Address,
    AudioDevice,
    CoreAudio,
    CoreAudioError,
    MacStream,
    Pid,
    Range,
    SoundFormat,
    code,
)
from pyrsos.gateway.sound.device import SoundDevice
from pyrsos.gateway.sound.mac_volume import MacMixer
from pyrsos.gateway.sound.stream import Format, SoundError, UnusableDevice

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the part in C is for macOS")

ROOT = Path(__file__).parents[3]
P = ctypes.c_void_p
UID = "AppleUSBAudioEngine:C-Media:USB Audio Device:14230000:2,1"
TICKS = 24_000_000  # of a Mac's clock, in a second
CARD, OUT, IN = 40, 41, 42  # the device and its two streams


@pytest.fixture(scope="session")
def lib(tmp_path_factory: pytest.TempPathFactory) -> Any:
    if sys.platform == "darwin":
        return coreaudio.library(coreaudio.library_path())
    if shutil.which(os.environ.get("CC", "cc")) is None:
        pytest.skip("no C compiler")
    built = tmp_path_factory.mktemp("sound") / "sound.so"
    subprocess.run(["sh", ROOT / "native/sound/build.sh", built], check=True)
    return coreaudio.library(built)


class Stamp(ctypes.Structure):
    _fields_ = [
        ("sample", F64),
        ("host", ctypes.c_uint64),
        ("scalar", F64),
        ("word", ctypes.c_uint64),
        ("smpte", ctypes.c_ubyte * 24),
        ("flags", U32),
        ("reserved", U32),
    ]


class Buffer(ctypes.Structure):
    _fields_ = [("channels", U32), ("bytes", U32), ("data", P)]


def buffers(*each: Buffer) -> Any:
    class List(ctypes.Structure):
        _fields_ = [("count", U32), ("buffers", Buffer * max(1, len(each)))]

    return List(len(each), (Buffer * max(1, len(each)))(*each))


CYCLE = ctypes.CFUNCTYPE(Pid, U32, P, P, P, P, P, P)


class Mac:
    """A Mac with one USB card. ``values`` has the properties; those in ``fixed`` cannot be
    set. ``after`` is called when one was set."""

    def __init__(self, plays: int = 2, hears: int = 1) -> None:
        usual = SoundFormat(48_000, code("lpcm"), 9, 4, 1, 4, 1, 32)
        self.values: dict[tuple[int, str, int, int], Any] = {
            (1, "dev#", ANY, 0): (U32 * 1)(CARD),
            (1, "rnlp", ANY, 0): P(1),  # the run loop of the main thread
            (CARD, "uid ", ANY, 0): UID,
            (CARD, "lnam", ANY, 0): "USB Audio Device",
            (CARD, "tran", ANY, 0): U32(code("usb ")),
            (CARD, "livn", ANY, 0): U32(1),
            (CARD, "oink", ANY, 0): Pid(-1),
            (CARD, "nsr#", ANY, 0): (Range * 2)(Range(44_100, 44_100), Range(48_000, 48_000)),
            (CARD, "nsrt", ANY, 0): F64(44_100),
            (CARD, "fsz#", ANY, 0): Range(15, 4_096),
            (CARD, "fsiz", ANY, 0): U32(1_024),
            (CARD, "stm#", OUTPUT, 0): (U32 * 1)(OUT) if plays else (U32 * 0)(),
            (CARD, "stm#", INPUT, 0): (U32 * 1)(IN) if hears else (U32 * 0)(),
            (CARD, "ltnc", OUTPUT, 0): U32(20),
            (OUT, "ltnc", ANY, 0): U32(4),
            (OUT, "sfmt", ANY, 0): usual,
            (IN, "sfmt", ANY, 0): usual,
        }
        self.fixed: set[str] = {"livn", "fsz#", "nsr#"}
        self.fails: dict[str, int] = {}
        self.after: Callable[[str], None] = lambda name: None
        self.plays, self.hears = plays, hears
        self.procs: dict[int, tuple[Any, int, bool]] = {}
        self.host = 1_000 * TICKS
        self.sample = 5_000.0  # the card's own count of frames
        self.played: list[float] = []  # the left channel
        self.right: list[float] = []
        self.asked = 0
        self.may_hear = 3
        self._strings: dict[int, bytes] = {}
        self.released = 0
        where, number = ctypes.POINTER(Address), ctypes.POINTER(U32)
        kinds: dict[str, tuple[Any, list[Any], Callable[..., Any]]] = {
            "AudioObjectHasProperty": (
                ctypes.c_ubyte,
                [U32, where],
                lambda o, a: self._key(o, a) in self.values,
            ),
            "AudioObjectIsPropertySettable": (Pid, [U32, where, P], self._settable),
            "AudioObjectGetPropertyDataSize": (Pid, [U32, where, U32, P, number], self._size),
            "AudioObjectGetPropertyData": (Pid, [U32, where, U32, P, number, P], self._get),
            "AudioObjectSetPropertyData": (Pid, [U32, where, U32, P, U32, P], self._set),
            "AudioDeviceCreateIOProcID": (Pid, [U32, P, P, ctypes.POINTER(P)], self._create),
            "AudioDeviceDestroyIOProcID": (Pid, [U32, P], self._destroy),
            "AudioDeviceStart": (Pid, [U32, P], lambda _, p: self._going(p, True)),
            "AudioDeviceStop": (Pid, [U32, P], lambda _, p: self._going(p, False)),
            "AudioGetCurrentHostTime": (ctypes.c_uint64, [], lambda: self.host),
            "AudioGetHostClockFrequency": (F64, [], lambda: float(TICKS)),
            "CFStringGetCString": (ctypes.c_ubyte, [P, P, ctypes.c_long, U32], self._string),
            "CFRelease": (None, [P], lambda _: setattr(self, "released", self.released + 1)),
        }
        for name, (result, arguments, function) in kinds.items():
            setattr(self, name, ctypes.CFUNCTYPE(result, *arguments)(function))
        self.on = CoreAudio(self, self, lambda: self.may_hear)

    @staticmethod
    def _key(thing: int, where: Any) -> tuple[int, str, int, int]:
        a = where.contents
        return thing, a.name.to_bytes(4, "big").decode(), a.scope, a.channel

    def _value(self, thing: int, where: Any) -> Any:
        value = self.values.get(self._key(thing, where))
        if isinstance(value, str):
            self._strings[len(self._strings) + 1] = value.encode()
            return P(len(self._strings))
        return value

    def _settable(self, thing: int, where: Any, out: int) -> int:
        good = self._key(thing, where)[1] not in self.fixed
        ctypes.cast(out, ctypes.POINTER(ctypes.c_ubyte))[0] = good
        return 0

    def _size(self, thing: int, where: Any, _: int, __: int, out: Any) -> int:
        value = self._value(thing, where)
        if value is None:
            return code("who?")
        out[0] = ctypes.sizeof(value)
        return self.fails.get(self._key(thing, where)[1], 0)

    def _get(self, thing: int, where: Any, _: int, __: int, size: Any, out: int) -> int:
        value = self._value(thing, where)
        assert size[0] >= ctypes.sizeof(value)
        if ctypes.sizeof(value):
            ctypes.memmove(out, ctypes.byref(value), ctypes.sizeof(value))
        return 0

    def _set(self, thing: int, where: Any, _: int, __: int, size: int, new: int) -> int:
        key = self._key(thing, where)
        assert key[1] not in self.fixed and size == ctypes.sizeof(self.values[key])
        if key[1] == "oink":  # the value given does not count
            now = self.values[key].value
            self.values[key] = Pid(os.getpid() if now == -1 else -1 if now == os.getpid() else now)
        else:
            self.values[key] = type(self.values[key]).from_buffer_copy(ctypes.string_at(new, size))
        self.after(key[1])
        return self.fails.get(f"set {key[1]}", 0)

    def _string(self, string: int, room: int, size: int, encoding: int) -> int:
        text = self._strings[string] + b"\0"
        assert encoding == 0x0800_0100 and size >= len(text)
        ctypes.memmove(room, text, len(text))
        return 1

    def _create(self, device: int, proc: int, client: int, out: Any) -> int:
        assert device == CARD
        self.procs[7 + len(self.procs)] = (CYCLE(proc), client, False)
        out[0] = P(6 + len(self.procs))
        return 0

    def _destroy(self, _: int, proc: int) -> int:
        del self.procs[proc]
        return 0

    def _going(self, proc: int, on: bool) -> int:
        self.procs[proc] = (*self.procs[proc][:2], on)
        return self.fails.get("start", 0) if on else 0

    def now(self, name: str, scope: int = ANY, channel: int = 0) -> Any:
        return self.values[CARD, name, scope, channel].value

    def put(self, name: str, value: Any, scope: int = ANY, channel: int = 0) -> None:
        self.values[CARD, name, scope, channel] = value

    def pass_ms(self, ms: float) -> None:
        self.host += round(ms * TICKS / 1_000)

    def cycle(self, frames: int = 480, heard: float = 0.25, ahead_ms: float = 15) -> None:
        """One round of CoreAudio's thread: the sound it brings is as old as the cycle is long,
        and the sound it takes is for ``ahead_ms`` later."""
        rate = self.now("nsrt")
        out = (F32 * (frames * max(1, self.plays)))()
        loud = array("f", [heard, -1.0][: max(1, self.hears)] * frames).tobytes()
        in_ = (F32 * (frames * max(1, self.hears))).from_buffer_copy(loud)
        before = Stamp(
            self.sample - frames, self.host - round(frames * TICKS / rate), 1, 0, (0,) * 24, 3
        )
        after = Stamp(
            self.sample + frames, self.host + round(ahead_ms * TICKS / 1_000), 1, 0, (0,) * 24, 3
        )
        now = Stamp(self.sample, self.host, 1, 0, (0,) * 24, 3)
        self.sample += frames
        given = buffers(Buffer(self.hears, ctypes.sizeof(in_), ctypes.addressof(in_)))
        taken = buffers(Buffer(self.plays, ctypes.sizeof(out), ctypes.addressof(out)))
        for call, client, going in list(self.procs.values()):
            if going:
                arguments = (given, before, taken, after)
                call(CARD, ctypes.byref(now), *(ctypes.byref(a) for a in arguments), client)
        self.played += out[:: max(1, self.plays)]
        self.right += out[1 :: max(1, self.plays)] if self.plays > 1 else []


def sound(*samples: int) -> bytes:
    return array("h", samples).tobytes()


def test_playback_takes_the_card_alone_at_48_khz_and_gives_it_back(lib: Any) -> None:
    it = Mac()
    out = MacStream(UID, "playback", "Card", it.on, lib)
    assert out.format == Format(1, 48_000) and it.now("nsrt") == 48_000
    assert it.now("oink") == os.getpid() and it.now("fsiz") == 512
    assert not out.drop_waits and out.available() == 3_840  # 80 ms
    assert out.write(sound(*[16_384] * 3_000)) == 3_000
    it.cycle()
    assert it.played == [0.0] * 480  # it starts when its buffer is full
    assert out.write(sound(*[-32_768] * 900)) == 840 and out.available() == 0
    it.cycle()
    assert it.played[480:] == [0.5] * 480 and it.right == it.played
    assert out.available() == 480
    out.close()
    assert not it.procs and it.now("oink") == -1
    assert it.released == 2  # the texts that macOS gave
    assert it.values[1, "rnlp", ANY, 0].value is None  # cards that come and go are seen


def test_where_playback_is_comes_from_the_times_of_macos(lib: Any) -> None:
    it = Mac()
    out = MacStream(UID, "playback", "Card", it.on, lib)
    assert out.delay() == 0
    out.write(bytes(2 * 3_840))
    assert out.delay() == 3_840  # nothing was played
    it.cycle(ahead_ms=15)  # the first frame is at the card 15 ms from now, and 24 frames later
    it.pass_ms(5)
    assert out.delay() == 3_840 + 480 + 24
    it.pass_ms(12.5)
    assert out.delay() == 3_840 - (120 - 24)
    it.pass_ms(1_000)  # no cycle came: no more was played than was taken
    assert out.delay() == 3_840 - 480


def test_sound_that_runs_dry_is_said_until_it_is_prepared_again(lib: Any) -> None:
    it = Mac()
    out = MacStream(UID, "playback", "Card", it.on, lib)
    out.write(sound(*[8_192] * 3_840))
    for _ in range(9):
        it.cycle()
    assert it.played == [0.25] * 3_840 + [0.0] * 480
    with pytest.raises(CoreAudioError, match="Card: playback: it ran out of sound") as dry:
        out.available()
    assert dry.value.ran_dry and not dry.value.held
    out.write(sound(*[1] * 3_840))
    it.cycle()
    assert set(it.played[4_320:]) == {0.0}  # nor does it start again by itself
    out.prepare()
    it.cycle()
    assert out.available() == 3_840


def test_what_waits_is_thrown_away_at_once(lib: Any) -> None:
    it = Mac()
    out = MacStream(UID, "playback", "Card", it.on, lib)
    out.write(sound(*[8_192] * 3_840))
    it.cycle()
    out.drop()
    out.prepare()
    assert out.write(sound(*[1] * 3_840)) == 480  # the card's thread has the rest until it is past
    it.cycle()
    assert it.played[480:] == [0.0] * 480  # it does not start on a buffer that is not full
    assert out.write(sound(*[2] * 3_840)) == 3_360
    it.cycle()
    assert it.played[960:] == [1 / 32_768] * 480


def test_captured_sound_is_the_first_channel_with_its_time(lib: Any) -> None:
    it = Mac(hears=2)
    it.put("ltnc", U32(48), INPUT)
    hears = MacStream(UID, "capture", "Card", it.on, lib)
    assert it.now("oink") == -1  # another program may listen too
    it.cycle()
    assert hears.available() == 0  # it was not started
    hears.start()
    it.cycle(heard=0.25)
    it.cycle(heard=2.0)  # louder than there is
    it.pass_ms(1)
    assert hears.available() == 960
    assert hears.read(500) == sound(*[8_192] * 480, *[32_767] * 20)
    assert hears.delay() == 460 + 48 + 48  # waiting, since the cycle, and in the card
    assert hears.read(4_000) == sound(*[32_767] * 460) and hears.read(10) == b""


def test_captured_sound_that_was_not_read_in_time_is_let_go(lib: Any) -> None:
    it = Mac()
    hears = MacStream(UID, "capture", "Card", it.on, lib)
    hears.start()
    for _ in range(21):  # 210 ms
        it.cycle()
    with pytest.raises(CoreAudioError, match="some was lost") as late:
        hears.available()
    assert late.value.ran_dry
    hears.prepare()
    hears.start()
    it.cycle(heard=0.5)
    assert hears.available() == 480 and hears.read(1) == sound(16_384)


def test_sound_that_coreaudio_left_out_breaks_what_is_played_and_heard(lib: Any) -> None:
    """A computer that was held up: the card goes on 42 ms later. On the air that is a hole
    in the burst, and it would last longer than it says."""
    it = Mac()
    out, hears = (MacStream(UID, w, "Card", it.on, lib) for w in ("playback", "capture"))
    it.sample += 2_048  # before it starts there is nothing to break
    hears.start()
    out.write(sound(*[8_192] * 3_840))
    it.cycle()
    it.cycle(frames=512)  # a cycle may be longer than the one before
    assert out.available() == 992 and hears.available() == 992
    it.sample += 2_048
    it.cycle()
    for stream in (out, hears):
        with pytest.raises(CoreAudioError, match="some was lost") as lost:
            stream.available()
        assert lost.value.ran_dry
        stream.prepare()
    hears.start()
    it.cycle()
    assert hears.available() == 480 and out.available() == 3_840


def test_both_directions_of_one_card(lib: Any) -> None:
    it = Mac()
    out, hears = (MacStream(UID, w, "Card", it.on, lib) for w in ("playback", "capture"))
    hears.start()
    out.write(sound(*[8_192] * 3_840))
    it.cycle()
    assert it.played == [0.25] * 480 and hears.available() == 480
    hears.close()
    assert it.now("oink") == os.getpid()
    out.close()
    assert it.now("oink") == -1


def test_the_card_is_given_back_with_the_last_stream_that_plays(lib: Any) -> None:
    """A stream whose thread hung closes late, when the card was opened again already."""
    it = Mac()
    late, now = (MacStream(UID, "playback", "Card", it.on, lib) for _ in range(2))
    late.close()
    late.close()
    assert it.now("oink") == os.getpid()
    now.close()
    assert it.now("oink") == -1


def test_a_card_that_cannot_be_taken_alone_is_refused_with_the_reason(lib: Any) -> None:
    it = Mac()
    del it.values[CARD, "oink", ANY, 0]
    with pytest.raises(UnusableDevice, match="Card cannot be used .* other programs' sound"):
        MacStream(UID, "playback", "Card", it.on, lib)
    MacStream(UID, "capture", "Card", it.on, lib).close()
    assert not it.procs


def test_a_card_in_use_is_said_and_left_as_it_is(lib: Any) -> None:
    for direction in ("playback", "capture"):
        it = Mac()
        it.put("oink", Pid(1))
        with pytest.raises(CoreAudioError, match="Card for .*another program uses it") as held:
            MacStream(UID, direction, "Card", it.on, lib)
        assert held.value.held and it.now("oink") == 1 and not it.procs


def test_a_card_that_does_not_start_is_given_back(lib: Any) -> None:
    it = Mac()
    it.fails["start"] = code("stop")
    with pytest.raises(CoreAudioError, match="cannot open Card for playback: macOS' audio service"):
        MacStream(UID, "playback", "Card", it.on, lib)
    assert not it.procs and it.now("oink") == -1


def test_a_program_that_may_not_hear_says_where_to_allow_it(lib: Any) -> None:
    it = Mac()
    it.may_hear = 2
    MacStream(UID, "playback", "Card", it.on, lib).close()
    with pytest.raises(UnusableDevice, match="Privacy & Security, Microphone"):
        MacStream(UID, "capture", "Card", it.on, lib)
    it.may_hear = 0  # macOS asks him now
    hears = MacStream(UID, "capture", "Card", it.on, lib)
    hears.available()
    it.may_hear = 2
    hears._looked = -1.0
    with pytest.raises(SoundError, match="Privacy & Security, Microphone"):
        hears.available()


@pytest.mark.parametrize(
    ("name", "value", "says"),
    [("livn", U32(0), "it was removed"), ("nsrt", F64(44_100), "another program changed its rate")],
)
def test_a_card_that_is_gone_or_was_changed_is_noticed(
    lib: Any, name: str, value: Any, says: str
) -> None:
    it = Mac()
    out = MacStream(UID, "playback", "Card", it.on, lib)
    out.available()
    it.put(name, value)
    out._looked = -1.0
    with pytest.raises(CoreAudioError, match=says) as lost:
        out.available()
    assert not lost.value.ran_dry


def test_a_card_that_cannot_be_used(lib: Any) -> None:
    it = Mac()
    with pytest.raises(CoreAudioError, match="cannot open Card: it was removed"):
        MacStream("another", "playback", "Card", it.on, lib)
    it.put("nsr#", (Range * 1)(Range(96_000, 96_000)))
    with pytest.raises(UnusableDevice, match=r"48 or 44\.1 kHz"):
        MacStream(UID, "playback", "Card", it.on, lib)
    assert it.now("oink") == -1
    it = Mac()
    it.values[OUT, "sfmt", ANY, 0] = SoundFormat(48_000, code("lpcm"), 12, 2, 1, 2, 1, 16)
    with pytest.raises(UnusableDevice, match="usual format"):
        MacStream(UID, "playback", "Card", it.on, lib)


def test_a_card_that_has_only_44_1_khz_is_used_at_that(lib: Any) -> None:
    it = Mac()
    it.put("nsr#", (Range * 1)(Range(8_000, 44_100)))
    assert MacStream(UID, "playback", "Card", it.on, lib).format == Format(1, 44_100)


def test_a_burst_through_the_device_of_every_system(lib: Any) -> None:
    """``SoundDevice`` on this stream: a burst goes out whole, and its times are those of its
    samples (decision 0119)."""
    it = Mac()

    class Clock:
        def monotonic_ms(self) -> int:
            return it.host * 1_000 // TICKS

        def utc_s(self) -> int | None:
            return None

    async def go() -> None:
        lost: list[str] = []
        streams = [MacStream(UID, w, "Card", it.on, lib) for w in ("playback", "capture")]
        device = SoundDevice(Clock(), streams[0], streams[1], lost.append)
        device.begin()
        times: list[int] = []
        device.service()
        device.play(sound(*[10_000] * 1_600), 400, times.append, times.append)  # 200 and 50 ms
        for _ in range(45):
            it.cycle()
            it.pass_ms(10)
            device.service()
            await asyncio.sleep(0)
        assert not lost and len(times) == 2
        loud = [i for i, x in enumerate(it.played) if x > 0.2]
        assert loud[-1] - loud[0] == pytest.approx(9_600, abs=60)
        first = 1_000_000 + 15 + (loud[0] + 24) / 48  # ms: the card plays it then
        assert times[0] == pytest.approx(first, abs=2) and times[1] - times[0] in range(198, 203)
        assert min(it.played[loud[0] + 200 : loud[-1] - 200]) > 0.29

    asyncio.run(go())


# ------------------------------------------------------------------------ volumes


def volume(it: Mac, scope: int, channels: tuple[int, ...], low: float, high: float) -> None:
    for channel in channels:
        it.put("vold", F32(low), scope, channel)
        it.put("vdb#", Range(low, high), scope, channel)


def test_volumes_are_percent_of_the_range_in_db() -> None:
    it = Mac()
    volume(it, OUTPUT, (1, 2), -40.0, 0.0)
    volume(it, INPUT, (0,), 0.0, 24.0)
    it.put("mute", U32(1), OUTPUT)
    it.put("mute", U32(1), INPUT)
    it.put("thru", U32(1), THROUGH)
    card = MacMixer(UID, UID, "Card", it.on)
    assert card.transmit() == 0 and card.receive() == 0
    assert card.set_transmit(75) and card.transmit() == 75
    assert [it.now("vold", OUTPUT, c) for c in (1, 2)] == [-10.0, -10.0]
    assert it.now("mute", OUTPUT) == it.now("thru", THROUGH) == 0 and it.now("mute", INPUT) == 1
    assert card.set_receive(50) and card.receive() == 50 and it.now("vold", INPUT) == 12.0
    assert it.now("mute", INPUT) == 0
    loud = card.loudness()
    assert loud is not None and len(loud) == 101
    assert (loud[0], loud[50], loud[100]) == (-40.0, -20.0, 0.0)


def test_a_card_without_volumes_says_so_and_is_unmuted_all_the_same() -> None:
    it = Mac()
    it.put("mute", U32(1), OUTPUT)
    card = MacMixer(UID, None, "Card", it.on)
    assert card.transmit() is None and card.receive() is None and card.loudness() is None
    assert not card.set_transmit(50) and not card.set_receive(50) and it.now("mute", OUTPUT) == 0
    volume(it, OUTPUT, (0,), -math.inf, 0.0)  # of no use for percent
    assert card.transmit() is None
    volume(it, OUTPUT, (0,), -40.0, 0.0)
    it.fixed.add("vold")
    assert card.transmit() is None
    it.put("dev#", None)
    with pytest.raises(CoreAudioError, match="cannot use the volumes of Card: it was removed"):
        MacMixer("gone", None, "Card", it.on).transmit()


# -------------------------------------------------------------------------- cards


def card(uid: str, name: str = "USB Audio Device", capture: bool = True, **more: Any) -> Any:
    return AudioDevice(more.get("object", 1), uid, name, more.get("usb", True), capture, True)


CMEDIA = UsbDevice("14-2.3", "0d8c", "0012", None, "C-Media", "USB Audio Device")
ICOM = UsbDevice("14-2.1", "0c26", "0036", "IC-705 12000123", "Icom Inc.", "IC-705")


def test_a_card_is_found_at_its_place_or_by_its_serial_number() -> None:
    icom = "AppleUSBAudioEngine:Icom Inc.:IC-705:IC-705 12000123:3,4"
    found = mac.sound_cards_among(
        [card(UID), card(icom, "IC-705"), card("BuiltInSpeakerDevice", usb=False)], [CMEDIA, ICOM]
    )
    assert [(c.id, c.name, c.capture, c.playback) for c in found] == [
        ("usb-14-2.1", "IC-705", True, True),
        ("usb-14-2.3", "USB Audio Device", True, True),
    ]
    assert found[0].usb == ICOM


def test_a_card_whose_usb_device_is_not_told_is_listed_by_its_uid() -> None:
    strange = card("com.example.v1.2:7", "Strange")
    (only,) = mac.sound_cards_among([strange], [CMEDIA, ICOM])
    assert only.id == "coreaudio:com.example.v1.2:7" and only.name == "Strange"
    assert only.usb.hub is None  # it is beside no radio


def test_a_card_never_gets_the_place_of_another_with_its_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two cards alike, and the USB device of the second is not in the registry yet: only
    the first is at the first one's place, or the modem would play through the wrong radio."""
    second = UID.replace("14230000", "14400000")
    monkeypatch.setattr(mac, "_audio", lambda: ((card(second), card(UID)), (CMEDIA,)))
    found = {c.id: c for c in mac.sound_cards()}
    assert sorted(found) == [f"coreaudio:{second}", "usb-14-2.3"]
    assert mac.endpoints_of("usb-14-2.3", "playback") == [UID]


def test_a_card_with_a_device_for_each_direction(monkeypatch: pytest.MonkeyPatch) -> None:
    out = AudioDevice(5, UID[:-2], "USB Audio Device", True, False, True)
    in_ = AudioDevice(6, UID[:-3] + "1", "USB Audio Device", True, True, False)
    asked: list[int] = []

    class On:
        def devices(self) -> tuple[AudioDevice, ...]:
            return out, in_

    def registry() -> list[dict[str, object]]:
        asked.append(1)
        numbers = {"idVendor": 0x0D8C, "idProduct": 0x12, "locationID": 0x14230000}
        return [{**numbers, "USB Product Name": "USB Audio Device"}]

    mac._seen.cache_clear()
    monkeypatch.setattr(coreaudio, "system", On)
    monkeypatch.setattr(mac, "_registry", registry)
    monkeypatch.setattr(discovery.sys, "platform", "darwin")
    (only,) = discovery.cards_present()
    assert only.capture and only.playback and only.id == "usb-14-2.3"
    here = DeviceRef(only.id, only.name)
    assert cards.pcm_name(here, "playback") == out.uid
    assert cards.pcm_name(here, "capture") == in_.uid
    assert cards.card_title(here) == "USB Audio Device"
    assert len(asked) == 1  # the devices did not change
    with pytest.raises(cards.CardMoved):
        cards.pcm_name(DeviceRef("usb-14-4", only.name), "capture")
    mac._seen.cache_clear()


def test_a_device_named_by_the_operator_is_taken_as_it_is() -> None:
    assert cards.pcm_name(DeviceRef("coreaudio:BlackHole2ch_UID"), "capture") == "BlackHole2ch_UID"


def test_who_has_the_card_is_said(monkeypatch: pytest.MonkeyPatch) -> None:
    it = Mac()
    monkeypatch.setattr(coreaudio, "system", lambda: it.on)
    monkeypatch.setattr(mac, "process", lambda pid: f"Logic (PID {pid})")
    monkeypatch.setattr(cards.sys, "platform", "darwin")
    here = DeviceRef("usb-14-2.3", "Device")
    message = "the sound card Device is in use by {}: close it"
    assert cards.held_message(here, UID, "capture") == message.format("another program")
    it.put("oink", Pid(99))
    assert cards.held_message(here, UID, "capture") == message.format("Logic (PID 99)")
