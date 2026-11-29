# SPDX-License-Identifier: AGPL-3.0-or-later
"""Duty-cycle accounting (spec 13.3, Guide 4).

Two limits: the longest continuous key-down, and the share of a rolling
window spent transmitting. Every transmission counts, control frames and
retransmissions included. A transmission that would break either limit is
delayed, never truncated: ``allows`` says whether it may start now and
``next_allowed_ms`` when it may.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

DUTY_WINDOW_MS = 600_000  # spec 13.3: 10 minutes


@dataclass(slots=True)
class DutyCycle:
    max_keydown_ms: int  # longest continuous key-down, from the link profile
    fraction: float  # permitted share of the window, per radio
    window_ms: int = DUTY_WINDOW_MS
    _spans: deque[tuple[int, int]] = field(default_factory=deque, repr=False)

    def __post_init__(self) -> None:
        if self.max_keydown_ms <= 0 or self.window_ms <= 0:
            raise ValueError("key-down limit and window must be positive")
        if not 0.0 < self.fraction <= 1.0:
            raise ValueError(f"duty fraction {self.fraction} not in (0, 1]")

    @property
    def budget_ms(self) -> int:
        """Transmit time allowed in any window."""
        return int(self.window_ms * self.fraction)

    def record(self, start_ms: int, end_ms: int) -> None:
        """A finished transmission, keyed from ``start_ms`` to ``end_ms``."""
        if end_ms < start_ms:
            raise ValueError("a transmission cannot end before it starts")
        while self._spans and self._spans[0][1] <= start_ms - self.window_ms:
            self._spans.popleft()  # out of every window from now on
        self._spans.append((start_ms, end_ms))

    def used_ms(self, t_ms: int) -> int:
        """Transmit time in the window ending at ``t_ms``."""
        since = t_ms - self.window_ms
        return sum(
            min(end, t_ms) - max(start, since)
            for start, end in self._spans
            if end > since and start < t_ms
        )

    def allows(self, now_ms: int, airtime_ms: int) -> bool:
        """Whether a transmission of ``airtime_ms`` may start at ``now_ms``.

        Earlier transmissions only leave the window as time passes, so the
        window ending when the new one ends is the binding one."""
        if airtime_ms <= 0 or airtime_ms > self.max_keydown_ms:
            return False  # nothing to account for, or too long (decision 0079)
        return self.used_ms(now_ms + airtime_ms) + airtime_ms <= self.budget_ms

    def next_allowed_ms(self, now_ms: int, airtime_ms: int) -> int | None:
        """The earliest start at or after ``now_ms`` for ``airtime_ms``; None if
        it can never start (longer than the key-down limit or the budget)."""
        if airtime_ms > self.max_keydown_ms or airtime_ms > self.budget_ms:
            return None
        if self.allows(now_ms, airtime_ms):
            return now_ms
        # Usage only falls as time passes, so search for the first start that fits.
        lo, hi = now_ms, max(now_ms, max(end for _, end in self._spans)) + self.window_ms
        while lo < hi:
            mid = (lo + hi) // 2
            if self.allows(mid, airtime_ms):
                hi = mid
            else:
                lo = mid + 1
        return lo
