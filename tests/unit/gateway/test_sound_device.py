# SPDX-License-Identifier: AGPL-3.0-or-later
"""The sound card's work for the modem, on scripted streams (T7.8; decision 0119)."""

import asyncio
import errno

import pytest

pytest.importorskip("numpy")

import numpy as np

from pyrsos.gateway.sound.alsa import AlsaError
from pyrsos.gateway.sound.convert import Resampler
from pyrsos.gateway.sound.device import (
    CONVERTED,
    SILENT_MS,
    STALL_MS,
    UNCERTAINTY_MS,
    SoundDevice,
)
from pyrsos.gateway.sound.stream import Format

BUFFER_MS = 80


class Clock:
    now = 1_000_000

    def monotonic_ms(self) -> int:
        return self.now

    def utc_s(self) -> int | None:
        return None


class Playing:
    """A playback stream whose card plays at the clock's pace."""

    drop_waits = False

    def __init__(self, clock: Clock, channels: int = 2, rate: int = 48_000) -> None:
        self.clock, self.format = clock, Format(channels, rate)
        self.sound: list[tuple[int, np.ndarray]] = []  # (frame it starts at, frames)
        self.written = 0
        self.played = 0.0
        self.at = clock.now
        self.frozen = False
        self.dead = False
        self.dropped = 0

    def _advance(self) -> None:
        if self.dead:
            raise AlsaError("write", errno.ENODEV, "No such device")
        if not self.frozen:
            self.played += (self.clock.now - self.at) * self.format.rate / 1_000
        self.at = self.clock.now
        if self.played > self.written and self.written:
            self.written = 0
            raise AlsaError("write", errno.EPIPE, "Broken pipe")

    def prepare(self) -> None:
        if self.dead:
            raise AlsaError("prepare", errno.ENODEV, "No such device")
        self.played, self.written, self.at = 0.0, 0, self.clock.now
        self.sound.append((-1, np.zeros(0)))

    def start(self) -> None: ...

    def drop(self) -> None:
        self.dropped += 1

    def available(self) -> int:
        self._advance()
        return max(0, BUFFER_MS * self.format.rate // 1_000 - self.written + int(self.played))

    def delay(self) -> int:
        return self.written - int(self.played)

    def write(self, sound: bytes) -> int:
        frames = np.frombuffer(sound, np.int16).reshape(-1, self.format.channels)
        assert (frames == frames[:, :1]).all()  # the same on both channels
        self.sound.append((self.written, frames[:, 0]))
        self.written += len(frames)
        return len(frames)

    def read(self, frames: int) -> bytes:
        raise NotImplementedError

    def close(self) -> None: ...


class Capturing(Playing):
    """A capture stream that hears a rising count on its left channel."""

    count = 0

    def available(self) -> int:
        if self.dead:
            raise AlsaError("read", errno.ENODEV, "No such device")
        if not self.frozen:
            self.played += (self.clock.now - self.at) * self.format.rate / 1_000
        self.at = self.clock.now
        if self.played - self.written > BUFFER_MS * self.format.rate / 1_000:
            raise AlsaError("read", errno.EPIPE, "Broken pipe")
        return int(self.played) - self.written

    def read(self, frames: int) -> bytes:
        self.written += frames
        sound = np.zeros((frames, self.format.channels), np.int16)
        sound[:, 0] = 1_000
        return sound.tobytes()

    def delay(self) -> int:
        return int(self.played) - self.written


class Heard:
    def __init__(self) -> None:
        self.pieces: list[tuple[int, int]] = []  # (samples, time)
        self.gaps: list[tuple[int, int]] = []
        self.failed = self.lost = 0

    def heard(self, audio: bytes, at_ms: int) -> None:
        self.pieces.append((len(audio) // 2, at_ms))

    def missed(self, samples: int, at_ms: int) -> None:
        self.gaps.append((samples, at_ms))

    def burst_failed(self) -> None:
        self.failed += 1

    def device_lost(self) -> None:
        self.lost += 1


class Rig:
    """A device whose thread is the test: ``run`` lets time pass."""

    def __init__(self, playing: Format | None = None, capturing: Format | None = None) -> None:
        playing, capturing = playing or Format(2, 48_000), capturing or Format(1, 48_000)
        self.clock = Clock()
        self.out = Playing(self.clock, playing.channels, playing.rate)
        self.into = Capturing(self.clock, capturing.channels, capturing.rate)
        self.ears = Heard()
        self.reasons: list[str] = []
        self.device = SoundDevice(self.clock, self.out, self.into, self.reasons.append)
        self.device.listener = self.ears
        self.device.begin()
        self.events: list[tuple[str, int]] = []

    async def run(self, ms: int, step: int = 10, rounds: bool = True) -> None:
        for _ in range(ms // step):
            self.clock.now += step
            if rounds and self.device._running:
                try:
                    self.device.service()
                except AlsaError as e:
                    self.device._lose(str(e))
            await asyncio.sleep(0)
            reason = self.device.stalled()
            if reason is not None:
                self.device._lose(reason)

    def play(self, ms: int = 500, lead_ms: int = 50) -> bytes:
        sound = (8_000 * np.sin(2 * np.pi * 1_500 * np.arange(ms * 8) / 8_000)).astype(np.int16)
        self.device.play(
            sound.tobytes(),
            lead_ms * 8,
            lambda at: self.events.append(("start", at)),
            lambda at: self.events.append(("end", at)),
        )
        return bytes(sound.tobytes())


def formats(
    *, playing: tuple[int, int] = (2, 48_000), capturing: tuple[int, int] = (1, 48_000)
) -> Rig:
    return Rig(Format(*playing), Format(*capturing))


@pytest.mark.parametrize(
    ("playing", "capturing"),
    [((2, 48_000), (1, 48_000)), ((2, 44_100), (2, 44_100)), ((1, 48_000), (2, 48_000))],
)
def test_a_burst_is_played_and_its_times_are_those_of_its_samples(
    playing: tuple[int, int], capturing: tuple[int, int]
) -> None:
    async def go() -> None:
        rig = formats(playing=playing, capturing=capturing)
        await rig.run(500)
        asked = rig.clock.now
        rig.play(500, 50)
        await rig.run(700)
        (what, start), (also, end) = rig.events
        assert (what, also) == ("start", "end")
        assert abs(start - (asked + BUFFER_MS + 50)) <= 12 and abs(end - start - 500) <= 2
        assert rig.clock.now >= end + UNCERTAINTY_MS
        # It is whole, and at its time: silence, the burst, silence.
        played = np.concatenate([s for _, s in rig.out.sound])
        loud = np.flatnonzero(np.abs(played) > 500)
        ms = (loud[-1] - loud[0]) * 1_000 / playing[1]
        assert abs(ms - 500) < 3
        assert not rig.reasons and rig.ears.failed == 0

    asyncio.run(go())


def test_the_end_is_not_reported_before_the_device_is_sure() -> None:
    async def go() -> None:
        rig = Rig()
        await rig.run(300)
        rig.play(500, 50)
        while not rig.events or rig.events[-1][0] != "end":
            before = rig.clock.now
            await rig.run(10)
        assert before - UNCERTAINTY_MS < rig.events[-1][1] <= rig.clock.now - UNCERTAINTY_MS

    asyncio.run(go())


def test_what_the_modem_hears_has_no_gap_and_the_right_times() -> None:
    async def go() -> None:
        rig = Rig(capturing=Format(2, 44_100))
        await rig.run(2_000)
        total = sum(samples for samples, _ in rig.ears.pieces)
        first, last = rig.ears.pieces[0], rig.ears.pieces[-1]
        assert abs((last[1] - first[1]) - (total - first[0]) / 8) <= 2
        assert not rig.ears.gaps

    asyncio.run(go())


def test_a_stopped_burst_is_silent_at_once_and_says_how_much_was_played() -> None:
    async def go() -> None:
        rig = Rig()
        await rig.run(300)
        rig.play(500, 50)
        await rig.run(BUFFER_MS + 50 + 200)
        assert abs(rig.device.stop() / 8 - 200) <= 12 and rig.out.dropped == 1
        later = len(rig.out.sound)
        await rig.run(1_000)
        assert not any(np.abs(s).max(initial=0) for _, s in rig.out.sound[later:])
        assert [what for what, _ in rig.events] == ["start"] and rig.device.stop() == 0
        rig.play(100)  # the next one goes
        await rig.run(400)
        assert [what for what, _ in rig.events] == ["start", "start", "end"]

    asyncio.run(go())


def test_a_card_that_stops_slowly_is_stopped_by_the_thread() -> None:
    # Windows waits for as long as the buffer is; PTT is released meanwhile (decision 0154).
    async def go() -> None:
        rig = Rig()
        rig.out.drop_waits = True
        await rig.run(300)
        rig.play(500, 50)
        await rig.run(BUFFER_MS + 50 + 200)
        assert abs(rig.device.stop() / 8 - 200) <= 12 and rig.out.dropped == 0
        rig.play(100)  # the next one may be asked for before that
        later = len(rig.out.sound)
        await rig.run(10)
        assert rig.out.dropped == 1
        await rig.run(400)
        assert [what for what, _ in rig.events] == ["start", "start", "end"]
        played = np.concatenate([s for _, s in rig.out.sound[later:]])
        loud = np.flatnonzero(np.abs(played) > 500)
        assert abs((loud[-1] - loud[0]) / 48 - 100) < 3  # nothing of the first one
        assert rig.out.dropped == 1 and not rig.reasons and not rig.ears.failed

    asyncio.run(go())


def test_a_burst_whose_sound_runs_dry_fails_and_the_device_goes_on() -> None:
    async def go() -> None:
        rig = Rig()
        await rig.run(300)
        rig.play()
        await rig.run(200)
        rig.clock.now += 150  # the thread did not run in time
        await rig.run(1_000)
        assert rig.ears.failed == 1 and not rig.reasons
        assert "end" not in dict(rig.events)
        rig.play(100)
        await rig.run(400)
        assert rig.events[-1][0] == "end"

    asyncio.run(go())


def test_sound_running_dry_between_bursts_fails_nothing() -> None:
    async def go() -> None:
        rig = Rig()
        await rig.run(300)
        rig.clock.now += 150
        await rig.run(300)
        assert rig.ears.failed == 0 and not rig.reasons and rig.device.notes

    asyncio.run(go())


def test_sound_not_read_in_time_is_reported_as_missed() -> None:
    async def go() -> None:
        rig = Rig()
        await rig.run(500)
        rig.clock.now += 300  # longer than the capture buffer
        await rig.run(500)
        ((samples, at),) = rig.ears.gaps
        assert samples / 8 >= 250
        heard = sum(n for n, _ in rig.ears.pieces) + samples
        span = rig.ears.pieces[-1][1] - rig.ears.pieces[0][1]
        assert abs(span - (heard - rig.ears.pieces[0][0]) / 8) <= 12  # the time is kept

    asyncio.run(go())


@pytest.mark.parametrize("what", ["playback", "capture"])
def test_a_device_that_disappears_is_lost_once(what: str) -> None:
    async def go() -> None:
        rig = Rig()
        await rig.run(300)
        rig.play()
        await rig.run(200)
        (rig.out if what == "playback" else rig.into).dead = True
        await rig.run(20)
        assert rig.ears.lost == 1 and rig.reasons == [
            f"{'write' if what == 'playback' else 'read'}: No such device"
        ]
        await rig.run(2_000)
        assert rig.ears.lost == 1 and len(rig.reasons) == 1

    asyncio.run(go())


@pytest.mark.parametrize("hangs", [False, True])
def test_a_burst_that_stands_still_loses_the_device(hangs: bool) -> None:
    """``hangs``: the thread itself is stuck in the driver."""

    async def go() -> None:
        rig = Rig()
        await rig.run(300)
        rig.play()
        await rig.run(200)
        rig.out.frozen = True
        await rig.run(STALL_MS - 10, rounds=not hangs)
        assert not rig.reasons
        await rig.run(40, rounds=not hangs)
        assert rig.ears.lost == 1 and "stopped playing" in rig.reasons[0]
        assert "end" not in dict(rig.events)

    asyncio.run(go())


def test_a_card_that_captures_nothing_is_lost() -> None:
    async def go() -> None:
        rig = Rig()
        await rig.run(300)
        rig.into.frozen = True
        await rig.run(SILENT_MS - 50)
        assert not rig.reasons
        await rig.run(100)
        assert rig.ears.lost == 1 and "nothing was captured" in rig.reasons[0]

    asyncio.run(go())


def test_a_gateway_far_behind_the_card_gives_it_up() -> None:
    async def go() -> None:
        rig = Rig()
        await rig.run(300)
        rig.device._hear(b"\0\0" * 400, rig.clock.now - SILENT_MS - 1, 0)
        assert rig.ears.lost == 1 and "behind the sound card" in rig.reasons[0]

    asyncio.run(go())


def with_thread(break_it: str) -> tuple[Rig, list[str]]:
    """A device with its real thread, whose card breaks in some way."""

    async def go() -> tuple[Rig, list[str]]:
        rig = Rig()
        rig.device._running = False
        closed: list[str] = []
        rig.out.close = lambda: closed.append("playback")  # type: ignore[method-assign]
        rig.into.close = lambda: closed.append("capture")  # type: ignore[method-assign]

        def broken() -> None:
            raise AlsaError("start", errno.EIO, "Input/output error")

        def unexpected() -> int:
            raise ValueError("odd")

        if break_it == "start":
            rig.into.start = broken  # type: ignore[method-assign]
            with pytest.raises(AlsaError):
                rig.device.open()
        else:
            rig.out.available = unexpected  # type: ignore[method-assign]
            rig.device.open()
            async with asyncio.timeout(2):
                while not rig.reasons or len(closed) < 2:
                    await asyncio.sleep(0.01)
        return rig, closed

    return asyncio.run(go())


def test_a_card_that_does_not_start_is_closed_again() -> None:
    rig, closed = with_thread("start")
    assert closed == ["playback", "capture"] and rig.ears.lost == 0


def test_an_unexpected_error_loses_the_device_and_closes_the_card() -> None:
    rig, closed = with_thread("running")
    assert closed == ["playback", "capture"] and rig.ears.lost == 1
    assert rig.reasons == ["the sound stopped: ValueError('odd')"]


def test_the_modems_sound_is_made_quieter_for_a_card_without_a_volume() -> None:
    # Decision 0132.
    async def go() -> None:
        peaks = []
        for gain in (1.0, 0.1):
            rig = Rig()
            rig.device.gain = gain
            rig.play()
            await rig.run(800)
            peaks.append(max(int(np.abs(s).max()) for _, s in rig.out.sound if len(s)))
        assert peaks[0] == pytest.approx(8_000, rel=0.1)
        assert peaks[1] == pytest.approx(peaks[0] / 10, rel=0.02)

    asyncio.run(go())


def test_how_loud_the_card_hears_leaves_the_stations_own_bursts_out() -> None:
    async def go() -> None:
        rig = Rig()
        assert rig.device.heard_level() is None
        await rig.run(500)
        level = rig.device.heard_level()
        assert level is not None and level.peak_dbfs == pytest.approx(-30.3, abs=0.1)
        pieces = len(rig.device._loudness)
        rig.play()
        await rig.run(400)
        assert len(rig.device._loudness) <= pieces + 1  # one was under way

    asyncio.run(go())


@pytest.mark.parametrize("rate", [48_000, 44_100])
def test_a_burst_is_converted_as_the_card_takes_it(
    rate: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Decision 0140: a long burst starts as soon as a short one. The pieces make the same
    # sound as the whole.
    async def go() -> None:
        sizes: list[int] = []
        convert = Resampler.convert

        def counted(self: Resampler, samples: np.ndarray) -> np.ndarray:
            if self is not rig.device._to_modem:  # that is what the card hears
                sizes.append(len(samples))
            return convert(self, samples)

        rig = Rig(Format(2, rate))
        await rig.run(300)
        monkeypatch.setattr(Resampler, "convert", counted)
        audio = np.frombuffer(rig.play(3_000, 0), np.int16)
        assert not sizes  # nothing yet: the radio is keyed already
        written = len(rig.out.sound)
        await rig.run(3_300)
        assert max(sizes) <= CONVERTED and [what for what, _ in rig.events] == ["start", "end"]
        played = np.concatenate([s for _, s in rig.out.sound[written:]])
        up = Resampler(8_000, rate)
        whole = convert(up, np.concatenate([audio, np.zeros(2 * round(up.delay), np.int16)]))
        whole = whole[round(up.delay * rate / 8_000) :]
        first = int(np.flatnonzero(played)[0]) - int(np.flatnonzero(whole)[0])
        assert np.array_equal(played[first : first + len(whole)], whole)

    asyncio.run(go())
