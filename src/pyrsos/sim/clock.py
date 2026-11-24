# SPDX-License-Identifier: AGPL-3.0-or-later
"""Simulated clocks (Guide 5.1, 6.1; spec 14.2).

The simulator owns true time; each station reads it through its own
``StationClock`` with an offset and a drift, so timing faults between
stations are reproducible. This module and gateway/clock.py are the only
places that may define where time comes from.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class TrueTime(Protocol):
    @property
    def now_ms(self) -> int: ...


@dataclass(slots=True)
class StationClock:
    """A station's view of true time: ``offset_ms`` plus ``drift_ppm`` parts
    per million of elapsed time, rounded down to whole milliseconds."""

    source: TrueTime
    offset_ms: int = 0
    drift_ppm: int = 0
    utc_base_s: int | None = None  # None: no synchronized time (spec 8.1)

    def monotonic_ms(self) -> int:
        t = self.source.now_ms
        return self.offset_ms + t + (t * self.drift_ppm) // 1_000_000

    def utc_s(self) -> int | None:
        if self.utc_base_s is None:
            return None
        return self.utc_base_s + self.source.now_ms // 1000
