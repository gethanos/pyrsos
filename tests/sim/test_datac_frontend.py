# SPDX-License-Identifier: AGPL-3.0-or-later
"""The band filter and the limiter before a receiver, against what a real band has
beside the signal: neighbours and static."""

import math

import numpy as np
import pytest

from pyrsos.adapters.datac import profile
from pyrsos.adapters.datac.codec2 import SAMPLE_RATE, Codec2, DatacMode
from pyrsos.adapters.datac.frontend import STEP, TAPS, FrontEnd
from pyrsos.adapters.datac.receiver import ModeReceiver
from pyrsos.link_api import Health
from pyrsos.sim.audio import NOISE_RMS, AudioChannel, AudioPath
from tests.codec2 import needs_codec2
from tests.sim.test_datac_adapter import two

BURSTS = 5


def heard(mode: DatacMode, snr_db: float, more: np.ndarray | None = None) -> int:
    """How many of five bursts arrive when ``more`` sounds beside them."""
    library, channel = Codec2(), AudioChannel(3)
    channel.set_path("SV1TEU", "QD1ABC", AudioPath(snr_db))
    sender, receiver = library.modem(mode), ModeReceiver(library, mode)
    sent, at = [bytes([i]) * mode.payload_bytes for i in range(BURSTS)], 12_000
    for payload in sent:
        audio = sender.modulate(payload)
        channel.send("SV1TEU", at, audio)
        at += len(audio) // 2 + 12_000
    sound = np.frombuffer(channel.listen("QD1ABC", 0, at), np.int16).astype(np.float64)
    if more is not None:
        sound += np.resize(more, at)
    audio = np.clip(sound, -32_768, 32_767).astype(np.int16).tobytes()
    sound_there = FrontEnd(mode.bandwidth_hz).hear(audio)
    found = [burst.payload for burst in receiver.receive(sound_there)]
    return sum(payload in found for payload in sent)


def carrier(hz: float, over_noise_db: float) -> np.ndarray:
    """Keyed: 90 ms on, 60 ms off."""
    at = np.arange(12 * SAMPLE_RATE)
    level = NOISE_RMS * math.sqrt(1.5) * 10 ** (over_noise_db / 20)
    tone: np.ndarray = level * np.sin(2 * np.pi * hz * at / SAMPLE_RATE) * (at % 1_200 < 720)
    return tone


def crashes() -> np.ndarray:
    """Three a second, 60 ms long, 30 dB above the noise."""
    draw, sound = np.random.default_rng(5), np.zeros(12 * SAMPLE_RATE)
    for start in draw.integers(0, len(sound) - 480, 36):
        fall = np.exp(-np.arange(480) / 120)
        sound[start : start + 480] += 30 * NOISE_RMS * fall * draw.standard_normal(480)
    return sound


@needs_codec2
@pytest.mark.parametrize("mode", [DatacMode.DATAC3, DatacMode.C54, DatacMode.C30])
def test_a_strong_neighbour_does_not_deafen_a_receiver(mode: DatacMode) -> None:
    assert heard(mode, 5.0, carrier(1_000, 25.0)) >= BURSTS - 1


@needs_codec2
@pytest.mark.parametrize("mode,snr_db", [(DatacMode.C54, 5.0), (DatacMode.DATAC4, 5.0)])
def test_static_crashes_do_not_hide_the_bursts(mode: DatacMode, snr_db: float) -> None:
    assert heard(mode, snr_db, crashes()) >= BURSTS - 1


@needs_codec2
@pytest.mark.parametrize("mode", DatacMode)
def test_a_strong_burst_after_silence_is_no_crash(mode: DatacMode) -> None:
    assert heard(mode, 35.0) == BURSTS


def tone(hz: float, level: float = 5_000.0) -> bytes:
    at = np.arange(2 * SAMPLE_RATE)
    return (level * np.sin(2 * np.pi * hz * at / SAMPLE_RATE)).astype(np.int16).tobytes()


def level_of(audio: bytes) -> float:
    sound = np.frombuffer(audio, np.int16)[TAPS:].astype(np.float64)
    return math.sqrt(float(np.mean(sound**2)))


@pytest.mark.parametrize(
    "hz,passes", [(1_140, True), (1_860, True), (1_000, False), (2_000, False)]
)
def test_the_filter_lets_the_mode_s_carriers_through(hz: int, passes: bool) -> None:
    share = level_of(FrontEnd(500).hear(tone(hz))) / level_of(tone(hz))
    assert share == pytest.approx(1.0, abs=0.1) if passes else share < 0.02


def test_what_follows_an_own_transmission_is_not_cut() -> None:
    noise = np.random.default_rng(1).normal(0, 1_000, SAMPLE_RATE).astype(np.int16).tobytes()
    front = FrontEnd(500)
    before = level_of(front.hear(noise))
    for _ in range(4):
        front.hear(bytes(2 * SAMPLE_RATE))
    assert level_of(front.hear(noise)) == pytest.approx(before, rel=0.05)


def test_pieces_of_any_length_give_the_same_sound() -> None:
    audio = np.random.default_rng(1).normal(0, 300, SAMPLE_RATE).astype(np.int16).tobytes()
    whole, pieces = FrontEnd(1_700), FrontEnd(1_700)
    parts = b"".join(pieces.hear(audio[at : at + 1_402]) for at in range(0, len(audio), 1_402))
    assert parts == whole.hear(audio)
    assert len(parts) == len(audio) // (2 * STEP) * 2 * STEP


@needs_codec2
@pytest.mark.parametrize("narrow,hz", [(False, 2_100), (True, 1_000)])
def test_a_station_receives_beside_a_strong_neighbour(narrow: bool, hz: int) -> None:
    # On a narrow channel the frame goes in three parts, and each has to arrive.
    sim, a, b = two(snr_db=5.0)
    if narrow:
        a.adapter.permit(frozenset(profile.NARROW_BURSTS))
    frame, hear = bytes(range(124)), b.adapter.heard
    neighbour, at = carrier(hz, 25.0), 0

    def beside(audio: bytes, at_ms: int) -> None:
        nonlocal at
        sound = np.frombuffer(audio, np.int16) + np.take(
            neighbour, range(at, at + len(audio) // 2), mode="wrap"
        )
        at += len(audio) // 2
        hear(np.rint(sound).astype(np.int16).tobytes(), at_ms)

    b.adapter.heard = beside  # type: ignore[method-assign]
    sim.run(until_ms=6_000)
    # The busy detector still hears everything, the neighbour too.
    assert Health.BUSY in [e.health for e in b.channel()]
    a.submit(frame)
    sim.run(until_ms=26_000)
    assert [f.data for f in b.frames()] == [frame]
