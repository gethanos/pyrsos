# SPDX-License-Identifier: AGPL-3.0-or-later
"""A clock the test moves by hand (Guide 6.1); sim/clock.py arrives with T2.5."""

from dataclasses import dataclass


@dataclass
class ManualClock:
    now_ms: int = 0
    utc: int | None = None

    def monotonic_ms(self) -> int:
        return self.now_ms

    def utc_s(self) -> int | None:
        return self.utc

    def advance(self, ms: int) -> None:
        self.now_ms += ms
