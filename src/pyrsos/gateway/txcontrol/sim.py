# SPDX-License-Identifier: AGPL-3.0-or-later
"""A simulated radio's PTT, with faults to inject (T2.6).

The transmit controller drives it like a real radio (Guide 6.6). It never
waits, so the simulator completes every call at once (``run_now``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING


@dataclass(slots=True)
class SimRadio:
    """A radio's PTT as the controller sees it, with faults to inject."""

    keyed: bool = False
    healthy: bool = True
    stuck: bool = False  # an unkey command does not take effect
    keyed_count: int = 0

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
        return not self.keyed


if TYPE_CHECKING:
    from pyrsos.gateway.txcontrol.interface import Ptt

    def _conforms(radio: SimRadio) -> Ptt:
        return radio  # mypy proves the simulated radio is a Ptt
