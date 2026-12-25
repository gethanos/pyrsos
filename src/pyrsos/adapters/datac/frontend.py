# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a receiver hears before the modem does: its own band, without the crashes.

Two steps, in this order. **A band filter** takes away what lies beside the mode's
carriers, since the modem compares the preamble with all the power it is given,
a neighbour's included. **A limiter** then cuts the peaks of static. It knows them
by the quietest 50 ms of the last 300: a peak above four times the median there
is cut to it.

The silence that stands for the station's own transmission has no level: a reply
that follows it is not cut for being louder than nothing.

The order matters. A limiter before the filter cuts a strong neighbour too, and
the pieces fall into the band. And it cuts, rather than silences: a strong burst
after a quiet moment looks like a crash at first, and its beginning, cut to an even
height, is still found. It needs NumPy (the ``modem`` extra).
"""

from __future__ import annotations

from collections import deque

import numpy as np

from pyrsos.adapters.datac.codec2 import SAMPLE_BYTES, SAMPLE_RATE

STEP = SAMPLE_RATE // 20  # 50 ms
# The level is the lowest median of so many steps. With more of them the start of a burst is
# cut for longer, and a second one over it does more harm; with 4, the limit rises while
# N30's preamble sounds, and strong bursts of it are lost (decision 0138).
STEPS = 6
CUT = 4.0  # times the level: less than that costs DATAC1 bursts in plain noise
LEAST = 8.0  # the level of a radio turned down almost to nothing
TAPS = 257
DELAY = TAPS // 2  # samples, 16 ms, by which the filter delays the sound
CENTRE_HZ = 1_500
# Half the width the filter lets through, by a mode's bandwidth: 4, 9 and 27 carriers.
HALF_HZ = {250: 210, 500: 420, 1_700: 900}


def _band(half_hz: int) -> np.ndarray:
    at = np.arange(TAPS) - DELAY
    width = 2 * half_hz / SAMPLE_RATE
    low_pass = width * np.sinc(width * at) * np.hamming(TAPS)
    taps: np.ndarray = 2 * low_pass * np.cos(2 * np.pi * CENTRE_HZ * at / SAMPLE_RATE)
    return taps


class FrontEnd:
    """Takes audio in pieces of any length; gives it back in steps of 50 ms."""

    def __init__(self, bandwidth_hz: int) -> None:
        self._taps = _band(HALF_HZ[bandwidth_hz])
        self._before = np.zeros(TAPS - 1)
        self._pending = b""
        self._levels: deque[float] = deque(maxlen=STEPS)

    def hear(self, audio: bytes) -> bytes:
        self._pending += audio
        size, out = STEP * SAMPLE_BYTES, []
        while len(self._pending) >= size:
            piece, self._pending = self._pending[:size], self._pending[size:]
            out.append(self._step(np.frombuffer(piece, np.int16).astype(np.float64)))
        return b"".join(out)

    def _step(self, samples: np.ndarray) -> bytes:
        joined = np.concatenate([self._before, samples])
        self._before = joined[-(TAPS - 1) :]
        inside = np.convolve(joined, self._taps, "valid")
        if np.count_nonzero(samples) > 0.9 * STEP:
            self._levels.append(max(LEAST, float(np.median(np.abs(inside)))))
        limit = min(32_767.0, CUT * min(self._levels, default=32_767.0))
        return np.rint(np.clip(inside, -limit, limit)).astype(np.int16).tobytes()
