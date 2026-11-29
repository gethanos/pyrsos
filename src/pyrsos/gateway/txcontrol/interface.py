# SPDX-License-Identifier: AGPL-3.0-or-later
"""Transmit controller contract (Guide 6.6, spec 13.3). The only path to PTT."""

from dataclasses import dataclass
from typing import Protocol


class TxDenied(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason  # "not_authorized" | "band" | "duty_cycle" | "radio_unhealthy" | ...


@dataclass(frozen=True, slots=True)
class TxRequest:
    channel_profile: int
    dial_hz: int
    occupied_hz: tuple[int, int]  # audio passband relative to dial
    est_airtime_ms: int

    def __post_init__(self) -> None:
        """The only way to key PTT takes no request that could slip past its
        checks: a negative airtime would pass the duty cycle, reversed offsets
        the band edges (decision 0079)."""
        low, high = self.occupied_hz
        if self.est_airtime_ms <= 0:
            raise ValueError(f"estimated airtime {self.est_airtime_ms} ms is not positive")
        if self.dial_hz <= 0:
            raise ValueError(f"dial frequency {self.dial_hz} Hz is not positive")
        if not low < high:
            raise ValueError(f"occupied band {self.occupied_hz} is empty or reversed")


class TxGrant(Protocol):
    async def __aenter__(self) -> "TxGrant": ...
    async def __aexit__(self, *exc: object) -> None:
        """Always unkeys and verifies PTT off, even on exceptions."""


class TransmitController(Protocol):
    async def request(self, req: TxRequest) -> TxGrant:
        """Checks authorization, band edges, listen period, duty cycle, radio health;
        raises TxDenied. The grant enforces max duration with a watchdog."""

    async def emergency_stop(self) -> None: ...
