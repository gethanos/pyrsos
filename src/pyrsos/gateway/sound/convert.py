# SPDX-License-Identifier: AGPL-3.0-or-later
"""Between the modem's 8 kHz and a sound card's rate (T7.8; decision 0119).

One low-pass filter does both directions at 48 and 44.1 kHz: flat to ``PASS_HZ``,
which holds every mode of the profile, and 60 dB down where an image or an alias
of that band would lie. It needs NumPy (the ``modem`` extra).
"""

from __future__ import annotations

from math import ceil, gcd, pi

import numpy as np

MODEM_RATE = 8_000
PASS_HZ = 2_800
STOP_HZ = MODEM_RATE - PASS_HZ
STOP_DB = 60.0


class Resampler:
    """Sound at one rate in, at the other out, piece by piece without a seam. What
    comes out is ``delay`` input samples late."""

    def __init__(self, rate_in: int, rate_out: int) -> None:
        common = gcd(rate_in, rate_out)
        self._up, self._down = rate_out // common, rate_in // common
        # A Kaiser window for the transition between the two edges.
        width = (STOP_HZ - PASS_HZ) / rate_in
        self._taps = taps = ceil((STOP_DB - 7.95) / (2.285 * 2 * pi * width)) + 1
        beta = 0.1102 * (STOP_DB - 8.7)
        t = np.arange(taps * self._up) / self._up - (taps - 1 / self._up) / 2
        cutoff = (PASS_HZ + STOP_HZ) / rate_in
        h = cutoff * np.sinc(cutoff * t) * np.kaiser(taps * self._up, beta)
        # One row for each place between two input samples, newest sample last.
        self._rows = h.reshape(taps, self._up).T[:, ::-1].astype(np.float32)
        self._rows /= self._rows.sum(axis=1, keepdims=True)
        self.delay = taps / 2
        self.reset()

    def reset(self) -> None:
        self._held = np.zeros(self._taps - 1, np.float32)
        self._next = 0  # where the next output lies, in steps of 1/up input samples

    def convert(self, samples: np.ndarray) -> np.ndarray:
        x = np.concatenate([self._held, samples.astype(np.float32)])
        end = len(samples) * self._up
        places = np.arange(self._next, end, self._down)
        self._next = self._next + len(places) * self._down - end
        self._held = x[len(x) - (self._taps - 1) :]
        if not len(places):
            return np.zeros(0, np.int16)
        windows = np.lib.stride_tricks.sliding_window_view(x, self._taps)
        y = np.einsum("ij,ij->i", windows[places // self._up], self._rows[places % self._up])
        whole: np.ndarray = np.clip(np.rint(y), -32_768, 32_767).astype(np.int16)
        return whole


__all__ = ["MODEM_RATE", "PASS_HZ", "Resampler"]
