# SPDX-License-Identifier: AGPL-3.0-or-later
"""Is anything on the channel? By the energy of the sound (T7.4; decision 0113).

The detector knows nothing of waveforms, so it senses signals of any kind. It
compares the power now with the noise floor, in the band of each mode, since a
narrow signal stands out more in a narrow band. The floor is a low quantile of
the power over the last two minutes: the quiet moments between signals.

On a narrow channel only the band of the narrow modes counts: what lies beside it
is not in the way (decision 0137).

Only a strong signal counts. The noise of a band rises and falls by some
decibels, and so does what a radio's automatic gain makes of it; a threshold
near the noise would call that a signal and keep the station from transmitting.
A weak signal is therefore not sensed here; the receivers find the weak bursts
of the modem itself.

A signal that is there for more than nine tenths of the time heard, which is two
minutes at most, becomes the floor and is no longer sensed; so is one that was
there before the detector first listened. It needs NumPy (the ``modem`` extra).
"""

from __future__ import annotations

from collections import deque

import numpy as np

from pyrsos.adapters.datac.codec2 import SAMPLE_BYTES, SAMPLE_RATE
from pyrsos.adapters.datac.profile import MODES, NARROW_MODE

STEP = SAMPLE_RATE // 20  # samples measured at a time: 50 ms
SMOOTH = 4  # steps averaged into the power now: 200 ms
FLOOR_STEPS = 120 * SAMPLE_RATE // STEP  # two minutes
FLOOR_QUANTILE = 0.1  # so that twelve silent seconds, as in a muted radio, are not the floor
FIRST_STEPS = 20  # a second of sound before the first assessment
BUSY_DB = 10.0  # above the floor: busy
CLEAR_DB = 7.0  # below this for HOLD steps: clear
HOLD = 10  # half a second, over which a fade does not look like the end


class BusyDetector:
    """Feed it all the audio in order; ``busy`` is None until it can tell."""

    def __init__(self, narrow: bool = False) -> None:
        self.busy: bool | None = None
        self.narrow = narrow  # can change at any time: every band is measured
        self._window = np.hanning(STEP)
        hz = np.arange(STEP // 2 + 1) * SAMPLE_RATE / STEP
        bands_hz = sorted({m.audio_hz for m in MODES.values()})
        self._bands = [(hz >= low) & (hz <= high) for low, high in bands_hz]
        self._narrow_band = bands_hz.index(MODES[NARROW_MODE].audio_hz)
        self._pending = b""
        self._recent: deque[np.ndarray] = deque(maxlen=SMOOTH)
        self._history: deque[np.ndarray] = deque(maxlen=FLOOR_STEPS)
        self._quiet_steps = 0

    def resume(self) -> None:
        """Listening again after a gap: the power before it says nothing now."""
        self._pending = b""
        self._recent.clear()
        self._quiet_steps = 0

    @property
    def settled(self) -> bool:
        """The power now rests on sound heard since the last gap."""
        return len(self._recent) == SMOOTH

    def hear(self, audio: bytes) -> None:
        self._pending += audio
        size = STEP * SAMPLE_BYTES
        while len(self._pending) >= size:
            piece, self._pending = self._pending[:size], self._pending[size:]
            self._step(np.frombuffer(piece, np.int16).astype(np.float64))

    def _step(self, samples: np.ndarray) -> None:
        spectrum = np.abs(np.fft.rfft(samples * self._window)) ** 2
        # One unit more, so that digital silence has a level too.
        self._recent.append(np.array([spectrum[band].sum() + 1.0 for band in self._bands]))
        if not self.settled:
            return
        power = np.mean(self._recent, axis=0)
        self._history.append(power)
        if len(self._history) < FIRST_STEPS:
            return
        floor = np.quantile(np.array(self._history), FLOOR_QUANTILE, axis=0)
        above = 10 * np.log10(power / floor)
        above_db = float(above[self._narrow_band] if self.narrow else np.max(above))
        if above_db >= BUSY_DB:
            self.busy, self._quiet_steps = True, 0
        elif above_db >= CLEAR_DB:
            self._quiet_steps = 0
        else:
            self._quiet_steps += 1
        if self.busy is None or (self.busy and self._quiet_steps >= HOLD):
            self.busy = False
