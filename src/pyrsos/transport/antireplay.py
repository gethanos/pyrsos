# SPDX-License-Identifier: AGPL-3.0-or-later
"""Anti-replay window (spec 4.4, validation step 7 of 5.4).

Sequence numbers only discard duplicates and stale frames; they never order
delivery (spec 4.4), so a missing sequence number never holds a later frame
back. ``ReplayWindow`` is one sequence space: a session direction, or one
source station's discovery frames. ``DiscoveryReplay`` keeps one window per
source callsign and forgets a source after the discovery idle limit.

Both are plain objects with no clock of their own: the caller passes the
monotonic time, as everything in the transport does (spec 15.1).
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field

from pyrsos.codec.constants import (
    ANTI_REPLAY_WINDOW_MAX,
    ANTI_REPLAY_WINDOW_MIN,
    SEQUENCE_HALF,
    SEQUENCE_MODULUS,
)

DISCOVERY_IDLE_LIMIT_MS = 120_000  # spec 4.4, 9.4: simulation default


class Verdict(enum.Enum):
    """The outcome of spec 4.4 for one frame; values match the W vectors."""

    ACCEPT = "accept"  # process the frame
    DUPLICATE = "duplicate"  # do not process again; only the duplicate response (9.3)
    STALE = "stale"  # discard


def _check_window(window: int) -> int:
    if not ANTI_REPLAY_WINDOW_MIN <= window <= ANTI_REPLAY_WINDOW_MAX:
        raise ValueError(
            f"anti-replay window {window} outside {ANTI_REPLAY_WINDOW_MIN}"
            f" to {ANTI_REPLAY_WINDOW_MAX} (spec 4.4)"
        )
    return window


@dataclass(slots=True)
class ReplayWindow:
    """The receive algorithm of spec 4.4 for one sequence space.

    ``bitmap`` bit k set means sequence ``highest - k`` was accepted, for k
    from 0 to window - 1. Memory is one integer of ``window`` bits, whatever
    arrives.
    """

    window: int
    highest: int | None = None
    bitmap: int = 0

    def __post_init__(self) -> None:
        _check_window(self.window)

    def check(self, seq: int) -> Verdict:
        """Classify ``seq`` and, when it is accepted, record it.

        Call this once per frame that passed CRC and envelope validation
        (spec 5.4 steps 1-6), before the payload is parsed (step 8).
        """
        if not 0 <= seq < SEQUENCE_MODULUS:
            raise ValueError(f"sequence number {seq} outside 16 bits (spec 4.4)")
        if self.highest is None:  # step 1: first frame in this direction
            self.highest, self.bitmap = seq, 1
            return Verdict.ACCEPT
        d = (seq - self.highest) % SEQUENCE_MODULUS  # step 2
        if 0 < d < SEQUENCE_HALF:  # step 3: newer
            self.bitmap = ((self.bitmap << d) | 1) & ((1 << self.window) - 1)
            self.highest = seq
            return Verdict.ACCEPT
        back = SEQUENCE_MODULUS - d  # how far behind highest, 1 to 32768
        if d == 0 or (back < self.window and self.bitmap >> back & 1):  # step 4
            return Verdict.DUPLICATE
        if back < self.window:  # step 5: older but new
            self.bitmap |= 1 << back
            return Verdict.ACCEPT
        return Verdict.STALE  # step 6


@dataclass(slots=True)
class _Source:
    window: ReplayWindow
    last_accept_ms: int


@dataclass(slots=True)
class DiscoveryReplay:
    """Discovery anti-replay: one window per source callsign (spec 4.4).

    A source's state is dropped once no frame from it has been accepted for
    ``idle_limit_ms``, so a restarted station (silent for that long after
    start-up, and starting at a new random sequence) is never judged stale.
    Only accepted frames refresh the source; duplicates and stale frames do
    not keep its state alive.
    """

    window: int
    idle_limit_ms: int = DISCOVERY_IDLE_LIMIT_MS
    _sources: dict[str, _Source] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        _check_window(self.window)
        if self.idle_limit_ms <= 0:
            raise ValueError("the discovery idle limit must be positive (spec 4.4)")

    def check(self, source: str, seq: int, now_ms: int) -> Verdict:
        """Classify a discovery frame from ``source`` received at ``now_ms``."""
        entry = self._sources.get(source)
        if entry is None or now_ms - entry.last_accept_ms >= self.idle_limit_ms:
            # Never heard, or idle: start afresh, so the frame is accepted (step 1).
            entry = self._sources[source] = _Source(ReplayWindow(self.window), now_ms)
        verdict = entry.window.check(seq)
        if verdict is Verdict.ACCEPT:
            entry.last_accept_ms = now_ms
        return verdict

    def expire(self, now_ms: int) -> None:
        """Drop every idle source, so memory follows the stations recently heard."""
        idle = [
            s for s, e in self._sources.items() if now_ms - e.last_accept_ms >= self.idle_limit_ms
        ]
        for s in idle:
            del self._sources[s]

    def __len__(self) -> int:
        return len(self._sources)
