# SPDX-License-Identifier: AGPL-3.0-or-later
"""The sound card on Windows (decision 0154). Its COM objects are made up here from tables
of functions, as Windows has them, so the tests run on any computer. No computer of CI has a
sound card."""

import asyncio
import ctypes
import sys
from collections.abc import Callable
from typing import Any

import pytest

from pyrsos.gateway.sound import com, wasapi, windows_volume
from pyrsos.gateway.sound.com import Com, ComError, Guid
from pyrsos.gateway.sound.stream import Format, UnusableDevice
from pyrsos.gateway.sound.wasapi import WasapiError, WasapiStream, Wave
from pyrsos.gateway.sound.windows_volume import Part, WindowsMixer, side_ways

P, U32, I32, I64, F = (
    ctypes.c_void_p,
    ctypes.c_uint32,
    ctypes.c_int,
    ctypes.c_int64,
    ctypes.c_float,
)
NO_INTERFACE = 0x80004002


class Thing:
    """A COM object: ``slots`` has the types and the function of each place."""

    def __init__(self, slots: dict[int, tuple[list[Any], Callable[..., int | None]]]) -> None:
        self.releases = 0
        self._table = (P * 24)()
        self._functions = []
        for slot, (types, function) in {**slots, 2: ([], self._release)}.items():
            made = ctypes.CFUNCTYPE(ctypes.c_long, P, *types)(self._answers(function))
            self._functions.append(made)
            self._table[slot] = ctypes.cast(made, P).value
        self._object = P(ctypes.addressof(self._table))

    @staticmethod
    def _answers(function: Callable[..., int | None]) -> Callable[..., int]:
        return lambda _this, *a: ctypes.c_int32(function(*a) or 0).value

    def _release(self) -> None:
        self.releases += 1

    @property
    def pointer(self) -> int:
        return ctypes.addressof(self._object)


def put(where: int, kind: Any, value: Any) -> None:
    ctypes.cast(where, ctypes.POINTER(kind))[0] = value


def iid(where: int) -> bytes:
    return ctypes.string_at(where, 16)


def is_(where: int, text: str) -> bool:
    return iid(where) == bytes(Guid(text).bytes)


class Card:
    """A device that plays or captures as fast as the test says."""

    def __init__(self, playback: bool = True, takes: tuple[Format, ...] | None = None) -> None:
        self.playback = playback
        self.takes = takes or (Format(2 if playback else 1, 48_000),)
        self.extensible_only = False
        self.steps: int | None = None  # the buffer has to be a multiple of this
        self.fails: dict[str, int] = {}
        self.size = 0
        self.wrote = self.gave = self.place = 0
        self.going = False
        self.stops = 0
        self.sound = b""
        self.opened: list[tuple[int, int]] = []
        self.flags = 0
        self.things: list[Thing] = []

    def thing(self, slots: dict[int, tuple[list[Any], Callable[..., int | None]]]) -> Thing:
        made = Thing(slots)
        self.things.append(made)
        return made

    def find(self, endpoint: str) -> Com:
        assert endpoint == "{it}"
        return Com(self.thing({3: ([P, U32, P, P], self._activate)}).pointer)

    def _activate(self, wanted: int, _context: int, _: int, out: int) -> int | None:
        assert is_(wanted, wasapi.CLIENT)
        if "activate" in self.fails:
            return self.fails["activate"]
        made = self.thing(
            {
                3: ([I32, U32, I64, I64, P, P], self._initialize),
                4: ([P], lambda out: put(out, U32, self.size)),
                6: ([P], self._padding),
                7: ([I32, P, P], self._supported),
                9: ([P, P], lambda usual, _: put(usual, I64, 100_000)),
                10: ([], lambda: setattr(self, "going", True)),
                11: ([], self._stopped),
                12: ([], self._reset),
                14: ([P, P], self._service),
            }
        )
        put(out, P, made.pointer)
        return None

    def _wave(self, where: int) -> Format:
        wave = ctypes.cast(where, ctypes.POINTER(Wave)).contents
        assert (wave.bits, wave.frame) == (16, 2 * wave.channels)
        return Format(wave.channels, wave.rate)

    def _supported(self, mode: int, wave: int, _: int) -> int | None:
        assert mode == 1
        plain = ctypes.cast(wave, ctypes.POINTER(Wave)).contents.tag == 1
        good = self._wave(wave) in self.takes and not (plain and self.extensible_only)
        return None if good else 0x88890008

    def _initialize(self, mode: int, flags: int, length: int, period: int, *_: int) -> int | None:
        assert (mode, flags, period) == (1, 0, 100_000)
        frames = round(length * self.takes[0].rate / 10_000_000)
        self.opened.append((length, frames))
        if "initialize" in self.fails:
            return self.fails["initialize"]
        if self.steps and frames % self.steps:
            self.size = (frames // self.steps + 1) * self.steps
            return 0x88890019
        self.size = frames
        return None

    def _padding(self, out: int) -> int | None:
        put(out, U32, self.wrote - self.gave)
        return self.fails.get("padding")

    def _stopped(self) -> None:
        self.going, self.stops = False, self.stops + 1

    def _reset(self) -> None:
        assert not self.going
        self.wrote = self.gave = self.place = 0

    def _service(self, wanted: int, out: int) -> None:
        if is_(wanted, wasapi.RENDER):
            made = self.thing({3: ([U32, P], self._room), 4: ([U32, U32], self._take)})
        elif is_(wanted, wasapi.CAPTURE):
            made = self.thing({3: ([P] * 5, self._piece), 4: ([U32], self._freed)})
        else:
            assert is_(wanted, wasapi.CLOCK)
            made = self.thing(  # it counts bytes, as clocks may
                {
                    3: ([P], lambda out: put(out, ctypes.c_uint64, 48_000 * 4)),
                    4: ([P, P], lambda out, _: put(out, ctypes.c_uint64, self.place * 4)),
                }
            )
        put(out, P, made.pointer)

    def _room(self, frames: int, out: int) -> None:
        assert frames <= self.size - (self.wrote - self.gave)
        self.memory = ctypes.create_string_buffer(frames * 2 * self.takes[0].channels)
        put(out, P, ctypes.addressof(self.memory))

    def _take(self, frames: int, _: int) -> None:
        self.sound += self.memory.raw
        self.wrote += frames

    def _piece(self, data: int, size: int, flags: int, *_: int) -> int | None:
        waiting = min(self.wrote - self.gave, 480)
        put(size, U32, waiting)
        put(flags, U32, self.flags)
        if not waiting:
            return 0x08890001
        self.memory = ctypes.create_string_buffer(b"\1\0" * waiting, waiting * 2)
        put(data, P, ctypes.addressof(self.memory))
        return None

    def _freed(self, frames: int) -> None:
        self.gave += frames


def test_playback_starts_when_its_buffer_is_full_and_knows_where_it_is() -> None:
    card = Card()
    out = WasapiStream("{it}", "playback", "Card", card.find)
    assert out.format == Format(2, 48_000) and out.available() == 3_840  # 80 ms
    assert out.write(bytes(range(200)) * 60) == 3_000 and not card.going
    assert out.write(bytes(840 * 4)) == 840 and card.going
    assert card.sound == bytes(range(200)) * 60 + bytes(840 * 4)
    card.gave, card.place = 960, 900  # taken from the buffer, and heard
    assert out.available() == 960 and out.delay() == 3_840 - 900
    card.gave = 3_840
    with pytest.raises(WasapiError, match="ran out of sound") as dry:
        out.available()
    assert dry.value.ran_dry and not dry.value.held
    out.prepare()
    assert not card.going and out.available() == 3_840 and out.delay() == 0
    out.write(bytes(3_840 * 4))
    assert card.going
    out.close()
    assert not card.going and [t.releases for t in card.things] == [1] * len(card.things)
    out.close()  # once is enough


def test_playback_that_ran_dry_is_noticed_when_the_driver_does_not_say_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [100.0]
    monkeypatch.setattr(wasapi.time, "perf_counter", lambda: now[0])
    card = Card()
    out = WasapiStream("{it}", "playback", "Card", card.find)
    out.write(bytes(3_840 * 4))
    now[0] += 0.05
    card.gave = card.place = 2_400
    assert out.available() == 2_400
    out.write(bytes(2_400 * 4))
    now[0] += 0.079
    assert out.available() == 0  # it lasts for 80 ms again
    now[0] += 0.22  # nobody wrote, and the driver says that the buffer is full
    with pytest.raises(WasapiError) as dry:
        out.available()
    assert dry.value.ran_dry
    out.prepare()
    assert out.available() == 3_840
    out.write(bytes(3_840 * 4))
    assert card.going and out.available() == 0


class Computer:
    """The device of 0119 on a card whose driver never says that playback ran dry. Time is
    the test's; ``pauses`` hold the sound's thread up between two of its steps."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, clock_goes_on: bool) -> None:
        from pyrsos.gateway.sound.device import SoundDevice

        self.now = 100.0
        self.clock_goes_on = clock_goes_on  # while playback has run dry
        self.pauses: list[float] = []  # each before the next piece is written
        monkeypatch.setattr(wasapi.time, "perf_counter", lambda: self.now)
        self.out, self.into = Card(), Card(playback=False)
        room = self.out._room

        def late_room(frames: int, out: int) -> None:
            if self.pauses:
                self.passes(self.pauses.pop(0))
            room(frames, out)

        monkeypatch.setattr(self.out, "_room", late_room)
        self.events: list[str] = []
        streams = (
            WasapiStream("{it}", way, "Card", card.find)
            for way, card in (("playback", self.out), ("capture", self.into))
        )
        self.device = SoundDevice(self, *streams, self.events.append)
        self.device.listener = self
        self.device.begin()

    def monotonic_ms(self) -> int:
        return round(self.now * 1_000)

    def utc_s(self) -> int | None:
        return None

    def heard(self, audio: bytes, at_ms: int) -> None: ...
    def missed(self, samples: int, at_ms: int) -> None: ...
    def device_lost(self) -> None: ...

    def burst_failed(self) -> None:
        self.events.append("failed")

    def passes(self, seconds: float) -> None:
        self.now += seconds
        frames = round(seconds * 48_000)
        if self.out.going:
            # It goes round its buffer: the numbers look as if something were left.
            place = self.out.place + frames
            self.out.place = place if self.clock_goes_on else min(place, self.out.wrote)
            self.out.gave = min(self.out.gave + frames, self.out.wrote - 100)
        self.into.wrote += frames
        self.into.gave = max(self.into.gave, self.into.wrote - self.into.size + 1)

    async def run(self, seconds: float) -> None:
        for _ in range(round(seconds * 100)):
            self.passes(0.01)
            self.device.service()
            await asyncio.sleep(0)

    def play(self) -> None:
        self.device.play(
            b"\1\1" * 4_000,  # 500 ms
            0,
            lambda _: self.events.append("started"),
            lambda _: self.events.append("whole"),
        )


@pytest.mark.parametrize("clock_goes_on", [True, False])
@pytest.mark.parametrize("where", ["between two rounds", "between the look and the write"])
@pytest.mark.parametrize(
    ("pause_s", "ends"), [(0.03, "whole"), (0.06, "whole"), (0.1, "failed"), (0.3, "failed")]
)
def test_a_pause_of_the_computer_breaks_a_burst_only_when_its_sound_ran_out(
    monkeypatch: pytest.MonkeyPatch, clock_goes_on: bool, where: str, pause_s: float, ends: str
) -> None:
    pytest.importorskip("numpy")

    async def go() -> None:
        computer = Computer(monkeypatch, clock_goes_on)
        await computer.run(0.2)
        computer.play()
        await computer.run(0.25)
        assert computer.events == ["started"]
        if where == "between two rounds":
            computer.passes(pause_s)
        else:
            computer.pauses.append(pause_s)
        await computer.run(1.0)
        assert computer.events == ["started", ends]
        computer.play()  # and the next one goes out
        await computer.run(1.0)
        assert computer.events == ["started", ends, "started", "whole"]

    asyncio.run(go())


def test_a_burst_that_breaks_just_before_a_long_piece_is_written_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A round that comes late writes much at once, which would hide a second pause."""
    pytest.importorskip("numpy")

    async def go() -> None:
        computer = Computer(monkeypatch, clock_goes_on=False)
        await computer.run(0.2)
        computer.play()
        await computer.run(0.25)
        computer.passes(0.05)
        computer.pauses.append(0.1)
        await computer.run(1.0)
        assert computer.events == ["started", "failed"]

    asyncio.run(go())


def test_capture_reads_every_piece_there_is() -> None:
    card = Card(playback=False)
    into = WasapiStream("{it}", "capture", None, card.find)
    assert into.format == Format(1, 48_000)
    assert card.size == 9_600  # 200 ms
    into.start()
    card.wrote = 1_200
    assert into.available() == 1_200 and into.delay() == 1_200
    assert into.read(1_200) == b"\1\0" * 1_200 and into.delay() == 0
    card.wrote, card.flags = 1_300, 2  # silence, whatever is in the memory
    assert into.read(into.available()) == bytes(200)
    assert into.read(480) == b""
    card.wrote += card.size
    with pytest.raises(WasapiError) as late:
        into.available()
    assert late.value.ran_dry
    stops = card.stops
    into.prepare()  # as the device does it, without stopping the card
    into.start()
    assert card.stops == stops and card.going and into.available() == 0


def test_the_first_format_that_the_card_takes() -> None:
    card = Card(takes=(Format(1, 44_100),))
    card.extensible_only = True
    out = WasapiStream("{it}", "playback", "Card", card.find)
    assert out.format == Format(1, 44_100)
    out.close()
    card = Card(takes=(Format(6, 96_000),))
    with pytest.raises(UnusableDevice, match="Card cannot be used for playback"):
        WasapiStream("{it}", "playback", "Card", card.find)
    assert [t.releases for t in card.things] == [1] * len(card.things)


def test_a_card_that_wants_its_buffer_in_steps() -> None:
    card = Card()
    card.steps = 1_024
    out = WasapiStream("{it}", "playback", "Card", card.find)
    assert card.opened == [(800_000, 3_840), (853_333, 4_096)] and out.available() == 4_096
    out.close()
    assert [t.releases for t in card.things] == [1] * len(card.things)


@pytest.mark.parametrize(
    ("where", "code", "says", "held"),
    [
        ("initialize", 0x8889000A, "Card for playback: another program uses it", True),
        ("initialize", 0x8889000E, "allow applications to take exclusive control", False),
        ("activate", 0x80070005, "privacy settings", False),
        ("activate", 0x80004005, "it does not answer", False),
        ("activate", 0x88890001, "Windows error 0x88890001", False),
    ],
)
def test_a_card_that_cannot_be_opened_says_why(
    where: str, code: int, says: str, held: bool
) -> None:
    card = Card()
    card.fails[where] = code
    with pytest.raises(WasapiError, match=says) as refused:
        WasapiStream("{it}", "playback", "Card", card.find)
    assert refused.value.held is held
    assert [t.releases for t in card.things] == [1] * len(card.things)


def test_a_card_that_is_pulled_out() -> None:
    card = Card()
    out = WasapiStream("{it}", "playback", "Card", card.find)
    card.fails["padding"] = 0x88890004
    with pytest.raises(WasapiError, match="Card: playback: it was removed") as gone:
        out.available()
    assert not gone.value.ran_dry and not gone.value.held


# ------------------------------------------------------------------- the volumes


class Parts:
    """A card's parts: its volume, a mute on the way from the input to the output, one on
    the program's way, and automatic gain at the input."""

    def __init__(self, hardware: bool = True, topology: bool = True) -> None:
        self.hardware, self.topology = hardware, topology
        self.db = {"out": -20.0, "in": 0.0}
        self.muted: dict[int, bool] = {}
        self.automatic = True
        self.things: list[Thing] = []
        #        part: (jack, parts before it, parts after it)
        self.graph: dict[int, tuple[bool, list[int], list[int]]] = {
            1: (True, [2], []),  # the speaker
            2: (False, [3, 5], [1]),  # the sum
            3: (False, [4], [2]),  # the program's mute
            4: (False, [], [3]),  # the program's stream
            5: (False, [6], [2]),  # the input's mute
            6: (True, [], [5, 7]),  # the microphone
            7: (False, [6], [8]),  # its automatic gain
            8: (False, [], []),  # what is captured
        }

    def thing(self, slots: dict[int, tuple[list[Any], Callable[..., int | None]]]) -> int:
        self.things.append(Thing(slots))
        return self.things[-1].pointer

    def find(self, endpoint: str) -> Com:
        return Com(self.thing({3: ([P, U32, P, P], lambda *a: self._activate(endpoint, *a))}))

    def _activate(self, way: str, wanted: int, _context: int, _: int, out: int) -> int | None:
        if is_(wanted, windows_volume.VOLUME):
            made = self.thing(
                {
                    6: ([F, P], lambda db, _: self.db.__setitem__(way, db)),
                    8: ([P], lambda out: put(out, F, self.db[way])),
                    14: ([I32, P], lambda on, _: self.muted.__setitem__(0, bool(on))),
                    19: ([P], lambda out: put(out, U32, 3 if self.hardware else 0)),
                    20: ([P, P, P], self._range),
                }
            )
        elif is_(wanted, windows_volume.TOPOLOGY) and self.topology:
            jack = self._connector(1 if way == "out" else 6)
            end = self.thing({8: ([P], lambda out: put(out, P, jack))})
            made = self.thing({4: ([U32, P], lambda _, out: put(out, P, end))})
        else:
            return NO_INTERFACE
        put(out, P, made)
        return None

    def _range(self, low: int, high: int, step: int) -> None:
        for where, value in ((low, -40.0), (high, 0.0), (step, 1.0)):
            put(where, F, value)

    def _connector(self, n: int) -> int:
        def interface(wanted: int, out: int) -> int | None:
            if is_(wanted, windows_volume.PART):
                put(out, P, self._part(n))
            elif (
                is_(wanted, windows_volume.CONNECTOR)
                and not self.graph[n][1]
                or is_(wanted, windows_volume.CONNECTOR)
                and self.graph[n][0]
            ):
                put(out, P, self._connector(n))
            else:
                return NO_INTERFACE
            return None

        kind = 2 if self.graph[n][0] else 3
        return self.thing({0: ([P, P], interface), 3: ([P], lambda out: put(out, I32, kind))})

    def _part(self, n: int) -> int:
        def parts(which: int) -> Callable[[int], int | None]:
            def answer(out: int) -> int | None:
                found = self.graph[n][which]
                if not found:
                    return 0x80070490
                made = self.thing(
                    {
                        3: ([P], lambda out: put(out, U32, len(found))),
                        4: ([U32, P], lambda i, out: put(out, P, self._part(found[i]))),
                    }
                )
                put(out, P, made)
                return None

            return answer

        def interface(wanted: int, out: int) -> int | None:
            if not is_(wanted, windows_volume.CONNECTOR) or n not in (1, 4, 6, 8):
                return NO_INTERFACE
            put(out, P, self._connector(n))
            return None

        def control(_context: int, wanted: int, out: int) -> int | None:
            if is_(wanted, windows_volume.MUTE) and n in (3, 5):
                slots = {3: ([I32, P], lambda on, _: self.muted.__setitem__(n, bool(on)))}
            elif is_(wanted, windows_volume.AUTOMATIC) and n == 7:
                slots = {4: ([I32, P], lambda on, _: setattr(self, "automatic", bool(on)))}
            else:
                return NO_INTERFACE
            put(out, P, self.thing(slots))
            return None

        return self.thing(
            {
                0: ([P, P], interface),
                4: ([P], lambda out: put(out, U32, n)),
                10: ([P], parts(1)),
                11: ([P], parts(2)),
                13: ([U32, P, P], control),
            }
        )


def test_the_volumes_are_the_cards_own_in_percent_of_its_range() -> None:
    card = Parts()
    mixer = WindowsMixer("out", "in", "Card", card.find)
    assert (mixer.transmit(), mixer.receive()) == (50, 100)
    assert mixer.set_transmit(10) and card.db["out"] == -36.0 and mixer.transmit() == 10
    assert mixer.set_receive(29) and mixer.receive() == 29
    loudness = mixer.loudness()
    assert loudness is not None and (loudness[0], loudness[50], loudness[100]) == (-40, -20, 0)
    assert [t.releases for t in card.things] == [1] * len(card.things)


def test_setting_a_volume_quiets_the_input_and_its_automatic_gain() -> None:
    card = Parts()
    assert WindowsMixer("out", "in", "Card", card.find).set_transmit(50)
    assert card.muted == {0: False, 5: True}  # the card's own is on, and the program's untouched
    assert not card.automatic
    assert [t.releases for t in card.things] == [1] * len(card.things)


def test_a_card_without_a_volume_or_that_does_not_show_its_parts() -> None:
    mixer = WindowsMixer("out", "in", "Card", Parts(hardware=False).find)
    assert mixer.transmit() is None and mixer.loudness() is None and not mixer.set_transmit(5)
    card = Parts(topology=False)
    assert WindowsMixer("out", "in", "Card", card.find).set_receive(50)
    assert card.db["in"] == -20.0 and card.automatic


def test_a_card_that_is_gone_says_so() -> None:
    def gone(_: str) -> Com:
        raise ComError(0x80070490)

    with pytest.raises(WasapiError, match="cannot open the volumes of Card: it is not there"):
        WindowsMixer("out", "in", "Card", gone).transmit()


def test_ways_that_share_a_part_leave_it_alone() -> None:
    none = Com(0)
    a, b, c, d = (Part(i, i == 4, none) for i in (1, 2, 3, 4))
    assert [p.id for p in side_ways([(a, b), (a, c, d)])] == [3, 4]
    assert side_ways([(d,)]) == []  # the jack alone


@pytest.mark.skipif(sys.platform != "win32", reason="it asks Windows")
def test_windows_has_the_objects() -> None:
    with pytest.raises(ComError):  # COM and the list of devices are there, and this one not
        com.device("{0.0.0.00000000}.{00000000-0000-0000-0000-000000000000}")


def test_the_format_has_the_layout_of_windows_and_says_so() -> None:
    assert ctypes.sizeof(Wave) == 40 and Wave.valid_bits.offset == 18
    assert getattr(Wave, "_layout_", None) == "ms"  # Python 3.19 refuses _pack_ without it
