# SPDX-License-Identifier: AGPL-3.0-or-later
"""A simulated radio's PTT, with faults to inject (T2.6).

The transmit controller drives it like a real radio (Guide 6.6). It never
waits, so the simulator completes every call at once (``run_now``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING


@dataclass(slots=True)
class SimRadio:
    """A radio's PTT as the controller sees it, with faults to inject."""

    keyed: bool = False
    healthy: bool = True
    stuck: bool = False  # an unkey command does not take effect
    keyed_count: int = 0
    tune_length: int = 1  # readbacks for which a tune still reads keyed
    tune_reads: int = 0
    tune_answer: str | None = None  # what the radio says when it refuses a tune
    tuned_at: list[int] = field(default_factory=list)
    dial_hz: int = 0
    reads_hz: int | None = None  # what its dial reads; None: the station's port has the dial

    async def key(self) -> None:
        self.keyed = True
        self.keyed_count += 1

    async def unkey(self) -> None:
        if not self.stuck:
            self.keyed = False

    def release(self) -> None:
        """The most direct path, such as dropping the serial PTT line."""
        self.keyed = False

    async def released(self) -> bool:
        if self.tune_reads:  # a tune still running, for this many readbacks
            self.tune_reads -= 1
            return False
        return not self.keyed

    async def where(self) -> int | None:
        return self.reads_hz

    async def dial(self, dial_hz: int) -> None:
        self.dial_hz = dial_hz

    async def tune(self) -> str | None:
        """A tune that reads keyed for ``tune_length`` readbacks, then ends on its
        own; with ``stuck`` it never ends."""
        self.tuned_at.append(self.dial_hz)
        self.tune_reads = self.tune_length
        return self.tune_answer
        self.keyed = self.stuck


if TYPE_CHECKING:
    from pyrsos.gateway.txcontrol.interface import Ptt

    def _conforms(radio: SimRadio) -> Ptt:
        return radio  # mypy proves the simulated radio is a Ptt
