# SPDX-License-Identifier: AGPL-3.0-or-later
"""The audio channel against what its model states (T7.2; decision 0111)."""

import math

import numpy as np
import pytest

from pyrsos.sim.audio import (
    DISTURBED,
    MODERATE,
    NOISE_RMS,
    SAMPLE_RATE,
    AudioChannel,
    AudioPath,
    Multipath,
    _analytic,
    fading,
)

A, B, C = "SV1TEU", "QD1ABC", "QK1A"


def tone(hz: float, seconds: float, level: float = 8_000.0) -> bytes:
    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return np.rint(level * np.sin(2 * math.pi * hz * t)).astype(np.int16).tobytes()


def heard(channel: AudioChannel, start: int, count: int, station: str = B) -> np.ndarray:
    return np.frombuffer(channel.listen(station, start, count), np.int16).astype(float)


def test_noise_has_its_level_and_a_seed_repeats_it() -> None:
    noise = heard(AudioChannel(1), 0, 400_000)
    assert np.std(noise) == pytest.approx(NOISE_RMS, rel=0.01)
    assert np.array_equal(noise, heard(AudioChannel(1), 0, 400_000))
    assert not np.array_equal(noise, heard(AudioChannel(2), 0, 400_000))
    assert abs(np.corrcoef(noise, heard(AudioChannel(1), 0, 400_000, C))[0, 1]) < 0.01


@pytest.mark.parametrize("multipath", [None, DISTURBED])
def test_the_audio_does_not_depend_on_how_it_is_read(multipath: Multipath | None) -> None:
    def channel() -> AudioChannel:
        c = AudioChannel(3)
        c.set_path(A, B, AudioPath(20.0, multipath, offset_hz=7.0, latency_ms=30))
        c.send(A, 1_000, tone(1_500, 2.0))
        return c

    whole = channel().listen(B, 0, 24_000)
    pieces, c, at = [], channel(), 0
    for size in (1, 7, 1_003, 239, 5, 1_024, 4_096, 24_000):
        size = min(size, 24_000 - at)
        pieces.append(c.listen(B, at, size))
        at += size
    joined = np.frombuffer(b"".join(pieces), np.int16).astype(int)
    # Joining straight lines at other places can turn a rounding: one step at most.
    assert np.abs(joined - np.frombuffer(whole, np.int16).astype(int)).max() <= 1


@pytest.mark.parametrize("snr_db", [0.0, 10.0, 25.0])
def test_the_signal_to_noise_ratio_is_that_of_the_burst_in_3_khz(snr_db: float) -> None:
    channel = AudioChannel(5)
    channel.set_path(A, B, AudioPath(snr_db))
    channel.send(A, 0, tone(1_500, 30.0))
    power = np.mean(heard(channel, 0, 240_000) ** 2) - np.mean(
        heard(AudioChannel(5), 0, 240_000) ** 2
    )
    noise_3_khz = NOISE_RMS**2 * 3_000 / 4_000
    assert 10 * math.log10(power / noise_3_khz) == pytest.approx(snr_db, abs=0.3)


@pytest.mark.parametrize("spread", [0.5, 1.0, 5.0])
def test_fading_has_the_power_the_spread_and_the_fades_of_the_model(spread: float) -> None:
    seconds = int(3_000 / spread)
    gain = fading(11, "path", spread, 0, seconds * SAMPLE_RATE)[::80]  # 100 a second
    assert np.mean(np.abs(gain) ** 2) == pytest.approx(1.0, abs=0.08)
    spectrum = np.abs(np.fft.fft(gain)) ** 2
    hz = np.fft.fftfreq(len(gain), 1 / 100)
    width = math.sqrt(np.sum(spectrum * hz**2) / np.sum(spectrum))
    assert width == pytest.approx(spread / 2, rel=0.06)  # the spread is two deviations
    # Fades 10 dB below the mean, a second: Rice's closed form for this spectrum.
    level = math.sqrt(0.1)
    expected = 2 * math.sqrt(math.pi) * (spread / 2) * level * math.exp(-0.1)
    below = np.abs(gain) < level
    assert np.sum(below[1:] & ~below[:-1]) / seconds == pytest.approx(expected, rel=0.1)


def test_the_two_paths_and_the_two_directions_fade_on_their_own() -> None:
    names = [f"{A}>{B}/0", f"{A}>{B}/1", f"{B}>{A}/0"]
    gains = [fading(7, n, 1.0, 0, 1_000 * SAMPLE_RATE)[::800] for n in names]
    for i, one in enumerate(gains):
        for other in gains[i + 1 :]:
            assert abs(np.mean(one * np.conj(other))) < 0.1


def test_a_burst_arrives_late_shifted_and_twice() -> None:
    quiet = np.fft.rfft(heard(AudioChannel(9), 0, SAMPLE_RATE))
    channel = AudioChannel(9)
    channel.set_path(A, B, AudioPath(30.0, offset_hz=37.0, latency_ms=250))
    channel.send(A, 0, tone(1_500, 2.0))
    assert np.array_equal(heard(channel, 0, 2_000), heard(AudioChannel(9), 0, 2_000))
    spectrum = np.abs(np.fft.rfft(heard(channel, 2_000, SAMPLE_RATE)))
    assert np.argmax(spectrum) == 1_537 and spectrum[1_537] > 20 * np.abs(quiet).max()
    # Through two paths a burst arrives twice, the second path's delay apart.
    channel.set_path(A, B, AudioPath(30.0, MODERATE))
    burst = np.rint(np.random.default_rng(1).normal(0, 5_000, 8_000)).astype(np.int16)
    channel.send(A, 40_000, burst.tobytes())
    sound = heard(channel, 40_000, 8_000)
    match = [
        abs(np.mean(sound[lag:] * _analytic(burst.astype(float))[: 8_000 - lag]))
        for lag in range(30)
    ]
    assert sorted(np.argsort(match)[-2:]) == [0, 8]  # 1 ms


def test_bursts_that_overlap_add_up_and_a_station_without_a_path_hears_nothing() -> None:
    channel = AudioChannel(13)
    channel.set_path(A, B, AudioPath(20.0))
    channel.set_path(C, B, AudioPath(14.0))
    channel.send(A, 0, tone(1_000, 1.0))
    channel.send(C, 4_000, tone(2_000, 1.0))
    spectrum = np.abs(np.fft.rfft(heard(channel, 4_000, 4_000)))
    assert {int(i) * 2 for i in np.argsort(spectrum)[-2:]} == {1_000, 2_000}
    ratio = 20 * math.log10(spectrum[500] / spectrum[1_000])
    assert ratio == pytest.approx(6.0, abs=0.7)
    assert channel.listen(A, 0, 8_000) == AudioChannel(13).listen(A, 0, 8_000)
    channel.forget_before(8_000)  # A's burst is over, C's is not
    assert [a.source for a in channel._arrivals[B]] == [C]
    assert channel.listen(B, 0, 0) == b""


def test_what_makes_no_sense_is_refused() -> None:
    channel = AudioChannel(1)
    with pytest.raises(ValueError, match="sound"):
        channel.send(A, 0, bytes(200))
    with pytest.raises(ValueError, match="spread"):
        Multipath(1.0, 0.0)


def test_a_stopped_burst_is_silent_from_there_and_others_are_not() -> None:
    def heard(stop: bool) -> bytes:
        channel = AudioChannel(1)
        channel.set_path("A", "B", AudioPath(20.0, latency_ms=10))
        channel.set_path("C", "B", AudioPath(20.0))
        tone = np.rint(8_000 * np.sin(np.arange(8_000) / 2)).astype(np.int16).tobytes()
        channel.send("A", 0, tone)
        channel.send("C", 12_000, tone)
        if stop:
            channel.stop("A", 4_000)
        return channel.listen("B", 0, 24_000)

    whole = np.frombuffer(heard(False), np.int16).astype(float)
    cut = np.frombuffer(heard(True), np.int16).astype(float)
    assert (whole[:4_080] == cut[:4_080]).all()  # as far as it had got, 10 ms later
    assert np.std(cut[4_080:8_000]) < 1.1 * NOISE_RMS < np.std(whole[4_080:8_000])
    assert (whole[12_000:] == cut[12_000:]).all()
