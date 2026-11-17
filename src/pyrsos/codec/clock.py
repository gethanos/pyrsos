# SPDX-License-Identifier: AGPL-3.0-or-later
"""Injected time (Guide 6.1, spec 15.1). Only gateway/clock.py and sim/clock.py read real clocks."""

from typing import Protocol


class Clock(Protocol):
    def monotonic_ms(self) -> int: ...
    def utc_s(self) -> int | None:
        """Unix seconds, or None when no synchronized time source exists."""
