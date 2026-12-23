# SPDX-License-Identifier: AGPL-3.0-or-later
"""One mode's receiver, with a spare for a burst that starts during another
(decision 0114).

The library's receiver keeps to the burst it has found until the end that burst
should have, and misses any that starts meanwhile, however strong. So when it
finds one, a spare receiver starts and looks for the next. There are never more
than two:

- **The first** runs all the time, exactly as it would alone, so whatever it can
  receive is received.
- **The spare** starts when the first finds a burst, and is closed once neither of
  them has been in one for a second. In that second it can still know a burst by
  its end, when it missed the beginning.

Both may receive the same burst, one by its beginning and the other by its end.
Such a pair is reported once: two results of one burst come within half its
length of each other, and two bursts of one station cannot.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from pyrsos.adapters.datac.codec2 import (
    SAMPLE_BYTES,
    SAMPLE_RATE,
    Codec2,
    DatacMode,
    DatacModem,
    Received,
)

KEEP_SPARE = SAMPLE_RATE  # one second


@dataclass(slots=True)
class _Running:
    modem: DatacModem
    since: int  # samples heard before it started


class ModeReceiver:
    """Takes all the audio in order, as ``DatacModem.receive`` does."""

    def __init__(self, library: Codec2, mode: DatacMode) -> None:
        self._library = library
        self._mode = mode
        self._heard = 0
        self._running = [_Running(library.modem(mode), 0)]
        self._burst = self._running[0].modem.burst_samples
        self._recent: list[Received] = []  # reported, less than half a burst ago
        self._keep_until = 0  # samples heard: the spare stays open until then

    @property
    def in_burst(self) -> bool:
        return self.bursts > 0

    @property
    def bursts(self) -> int:
        """How many bursts are being received now: 2 when they overlap."""
        return sum(r.modem.in_burst for r in self._running)

    @property
    def running(self) -> int:
        """How many receivers are open: 1, or 2 with the spare."""
        return len(self._running)

    def close(self) -> None:
        for r in self._running:
            r.modem.close()
        self._running.clear()

    def receive(self, audio: bytes) -> list[Received]:
        self._heard += len(audio) // SAMPLE_BYTES
        ended = [
            replace(burst, end_sample=r.since + burst.end_sample)
            for r in self._running
            for burst in r.modem.receive(audio)
        ]
        # A result with a payload first, so that a failure of the same burst yields.
        ended.sort(key=lambda b: (b.payload is None, b.end_sample))
        found = [burst for burst in ended if self._is_new(burst)]
        self._keep_spare()
        return sorted(found, key=lambda b: b.end_sample)

    def _is_new(self, burst: Received) -> bool:
        near = self._burst // 2
        self._recent = [r for r in self._recent if abs(burst.end_sample - r.end_sample) < near]
        if any(burst.payload in (None, r.payload) for r in self._recent):
            return False
        self._recent.append(burst)
        return True

    def _keep_spare(self) -> None:
        if self.in_burst:
            self._keep_until = self._heard + KEEP_SPARE
            if self.running == 1:
                self._running.append(_Running(self._library.modem(self._mode), self._heard))
        elif self.running == 2 and self._heard >= self._keep_until:
            self._running.pop().modem.close()
