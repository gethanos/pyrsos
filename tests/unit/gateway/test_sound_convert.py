# SPDX-License-Identifier: AGPL-3.0-or-later
"""The conversion between the modem's rate and a card's (T7.8; decision 0119)."""

import pytest

pytest.importorskip("numpy")

import numpy as np

from pyrsos.adapters.datac.profile import MODES
from pyrsos.gateway.sound.convert import MODEM_RATE, PASS_HZ, Resampler


def tone(hz: float, rate: int, seconds: float = 0.5) -> "np.ndarray":
    return 10_000 * np.sin(2 * np.pi * hz * np.arange(round(rate * seconds)) / rate)


def level_db(sound: "np.ndarray", rate: int, keep: tuple[float, float]) -> float:
    """The strongest tone between two frequencies, against ``tone``'s."""
    middle = sound[len(sound) // 10 : -len(sound) // 10]
    spectrum = np.abs(np.fft.rfft(middle * np.hanning(len(middle)))) / len(middle) * 4
    hz = np.arange(len(spectrum)) * rate / len(middle)
    peak = spectrum[(hz >= keep[0]) & (hz <= keep[1])].max()
    return float(20 * np.log10(peak / 10_000 + 1e-9))


@pytest.mark.parametrize("rate", [48_000, 44_100])
def test_every_mode_passes_flat_and_images_and_aliases_do_not(rate: int) -> None:
    low = min(m.audio_hz[0] for m in MODES.values())
    high = max(m.audio_hz[1] for m in MODES.values())
    assert high <= PASS_HZ
    for hz in (low, 1_500, high):
        up = Resampler(MODEM_RATE, rate).convert(tone(hz, MODEM_RATE))
        assert abs(level_db(up, rate, (hz - 50, hz + 50))) < 0.2
        assert level_db(up, rate, (hz + 200, rate / 2)) < -55
        down = Resampler(rate, MODEM_RATE).convert(tone(hz, rate))
        assert abs(level_db(down, MODEM_RATE, (hz - 50, hz + 50))) < 0.2
        alias = Resampler(rate, MODEM_RATE).convert(tone(MODEM_RATE - hz, rate))
        assert level_db(alias, MODEM_RATE, (0, 4_000)) < -55


@pytest.mark.parametrize("rates", [(48_000, 8_000), (44_100, 8_000), (8_000, 44_100)])
def test_pieces_join_without_a_seam(rates: tuple[int, int]) -> None:
    sound = np.random.default_rng(1).integers(-9_000, 9_000, rates[0])
    whole = Resampler(*rates).convert(sound)
    assert len(whole) == rates[1]
    one = Resampler(*rates)
    pieces = np.concatenate([one.convert(p) for p in np.array_split(sound, 97)])
    assert np.array_equal(whole, pieces)
