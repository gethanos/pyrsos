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
    by_hand: bool = False  # the operator's own act, such as a tune: no hold applies
    anyway: bool = False  # he sends it although the channel is busy (decision 0130)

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


class Ptt(Protocol):
    """A radio's PTT as the transmit controller and start-up drive it, simulated
    or real (Guide 4, PTT release paths)."""

    @property
    def healthy(self) -> bool:
        """The radio answers over its control link."""

    @property
    def keyed(self) -> bool:
        """Keyed as far as is known: from a key until a readback finds it released."""

    async def key(self) -> None: ...

    async def unkey(self) -> None:
        """The normal unkey command."""

    def release(self) -> None:
        """The most direct release the radio offers, started at once without waiting,
        such as dropping the serial PTT line."""

    async def released(self) -> bool:
        """Reads PTT back from the radio: True only when it reads released; raises
        when it cannot be read."""

    async def where(self) -> int | None:
        """The frequency the radio's dial reads now; None for a radio that has no dial
        to read. Raises when it cannot be read."""

    async def dial(self, dial_hz: int) -> None:
        """Sets the radio to ``dial_hz`` for a tune; raises unless it then reads
        that frequency back."""

    async def tune(self) -> str | None:
        """Starts the radio's tuner, which transmits until it ends on its own. Returns
        what the radio answered if it refused, which some do and tune all the same;
        raises when it did not answer."""


class TxGrant(Protocol):
    async def __aenter__(self) -> "TxGrant": ...
    async def __aexit__(self, *exc: object) -> None:
        """Always unkeys and verifies PTT off, even on exceptions."""


class TransmitController(Protocol):
    async def request(self, req: TxRequest) -> TxGrant:
        """Checks authorization, band edges, listen period, duty cycle, radio health;
        raises TxDenied. The grant enforces max duration with a watchdog."""

    async def emergency_stop(self) -> None: ...
