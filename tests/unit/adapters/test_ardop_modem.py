# SPDX-License-Identifier: AGPL-3.0-or-later
"""The binding to the ARDOP library, and the numbers of its profile (decision 0121)."""

import random
import tomllib
from pathlib import Path

import pytest

pytest.importorskip("numpy")

import numpy as np

from pyrsos.adapters.ardop import profile
from pyrsos.adapters.ardop.modem import (
    PAYLOAD_BYTES,
    SAMPLE_BYTES,
    SAMPLE_RATE,
    ArdopError,
    ArdopModem,
    Received,
    Resampler,
    library_path,
)
from tests.ardop import needs_ardop

SECOND = bytes(SAMPLE_RATE * SAMPLE_BYTES)
REGISTRY = Path(__file__).parents[3] / "docs/registry/link-profiles.toml"


def data(size: int, seed: int = 1) -> bytes:
    return random.Random(seed).randbytes(size)


def hear(modem: ArdopModem, audio: bytes, piece: int = 800) -> list[Received]:
    return [r for at in range(0, len(audio), piece) for r in modem.receive(audio[at : at + piece])]


def noise(samples: int, seed: int) -> np.ndarray:
    """Noise around the modem's carrier, too strong for any one burst."""
    spectrum = np.fft.rfft(np.random.default_rng(seed).normal(0, 1, samples))
    spectrum[abs(np.fft.rfftfreq(samples, 1 / SAMPLE_RATE) - 1_500) > 100] = 0
    sound: np.ndarray = np.fft.irfft(spectrum, samples)
    return sound * 10_000 / sound.std()


@needs_ardop
def test_data_of_every_length_comes_back_exactly() -> None:
    sender, receiver = ArdopModem(), ArdopModem()
    for size in (1, 2, 21, 63, 64, 64):
        sent = data(size, size)
        audio = sender.modulate(sent)
        assert abs(len(audio) / SAMPLE_BYTES / 8 - profile.BURST_MS) < 5
        (got,) = hear(receiver, SECOND + audio + SECOND, 2 * 401)
        assert got.payload == sent


@needs_ardop
def test_the_same_data_sent_twice_is_received_twice() -> None:
    # ardopcf itself hides a frame that repeats the last one.
    sender, receiver = ArdopModem(), ArdopModem()
    audio = SECOND + (sender.modulate(data(64)) + SECOND) * 2
    got = hear(receiver, audio)
    assert [r.payload for r in got] == [data(64)] * 2
    ends = [r.end_sample for r in got]
    assert ends == sorted(ends) and ends[-1] <= len(audio) // SAMPLE_BYTES


@needs_ardop
def test_a_failed_burst_does_not_help_the_next_one() -> None:
    # ardopcf itself joins the repeats of a failed frame, and would receive the second:
    # it is told nothing of what the frames are, so it joins whatever follows.
    sender, receiver = ArdopModem(), ArdopModem()
    burst = np.frombuffer(sender.modulate(data(64)), np.int16)
    start = SAMPLE_RATE // 2  # the data follows the leader, 0.5 s into the burst
    heard = SECOND
    for seed in range(4):
        sound = burst + np.concatenate([np.zeros(start), noise(len(burst) - start, seed)])
        heard += np.clip(sound, -32_768, 32_767).astype(np.int16).tobytes() + SECOND * 2
    assert [r.payload for r in hear(receiver, heard)] == [None] * 4


@needs_ardop
def test_each_modem_is_its_own_and_starts_afresh() -> None:
    one, other = ArdopModem(), ArdopModem()
    burst = SECOND + one.modulate(data(64))
    assert hear(one, burst[: len(burst) // 2]) == []
    assert one.in_burst and one.busy and not other.in_burst and not other.busy
    one.reset()
    assert not one.in_burst and not one.busy
    (got,) = hear(one, burst + SECOND)
    assert got.payload == data(64) and got.end_sample <= len(burst + SECOND) // SAMPLE_BYTES


@needs_ardop
def test_what_is_no_burst_is_refused() -> None:
    modem = ArdopModem()
    for size in (0, 65):
        with pytest.raises(ValueError, match=f"1 to 64 bytes, not {size}"):
            modem.modulate(bytes(size))
    assert modem.receive(b"") == []


def test_a_missing_or_foreign_library_is_named(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("PYRSOS_ARDOP", "/nowhere/libpyrsos-ardop.so")
    assert library_path() == "/nowhere/libpyrsos-ardop.so"
    with pytest.raises(ArdopError, match="nowhere"):
        ArdopModem()
    foreign = tmp_path / "libother.so"
    foreign.write_bytes(b"no library")
    with pytest.raises(ArdopError, match="libother"):
        ArdopModem(str(foreign))


# ------------------------------------------------------------ the change of rate


@pytest.mark.parametrize(("up", "down", "rate"), [(3, 2, 8_000), (2, 3, 12_000)])
def test_the_change_of_rate_keeps_the_band_whatever_the_pieces(
    up: int, down: int, rate: int
) -> None:
    for hz in (500, 1_500, 2_500):
        sound = np.sin(2 * np.pi * hz * np.arange(rate) / rate)
        whole = Resampler(up, down).feed(sound)
        pieces = Resampler(up, down)
        cut = [pieces.feed(piece) for piece in np.split(sound, [1, 2, 40, 41, 5_000])]
        assert np.allclose(np.concatenate(cut), whole)
        assert len(whole) == rate * up // down
        assert np.sqrt(2) * whole[500:-500].std() == pytest.approx(1.0, abs=0.05)


# --------------------------------------------------------------------- the profile


def test_the_profile_is_the_registrys_and_never_for_the_air() -> None:
    entries = tomllib.loads(REGISTRY.read_text(encoding="utf-8"))["profile"]
    (entry,) = [p for p in entries if p["id"] == profile.PROFILE.profile_id]
    assert entry["version"] == profile.PROFILE.version and entry["rf"] is False
    assert (entry["mtu"], entry["discovery_max"]) == (profile.MTU, profile.DISCOVERY_MAX)
    (mode,) = entry["mode"]
    assert entry["robust_mode"] == mode["mode"] == profile.MODE
    assert mode["payload_bytes"] == PAYLOAD_BYTES == profile.MTU
    assert mode["burst_ms"] == profile.BURST_MS == entry["max_burst_s"] * 1_000
    assert tuple(mode["audio_hz"]) == profile.AUDIO_HZ
