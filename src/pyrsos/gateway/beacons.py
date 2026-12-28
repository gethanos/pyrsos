# SPDX-License-Identifier: AGPL-3.0-or-later
"""The station's own beacons, by which others see that it is there (decision 0148).

They are off until the operator turns them on, since the station then transmits by itself.
"""

from __future__ import annotations

from typing import Any

from pyrsos.gateway.store import Store
from pyrsos.transport.runtime import StationRuntime

SHORTEST_MS = 600_000  # between two beacons of a station on a real radio


class Beacons:
    """What the operator chose holds over a restart. Until he does, the station beacons
    as it is configured."""

    def __init__(self, runtime: StationRuntime, store: Store) -> None:
        self._runtime, self._store = runtime, store
        chosen = store.beacons()
        if chosen is not None:
            runtime.send_beacons(chosen)

    def choose(self, on: bool) -> None:
        """Nothing changes if the store fails."""
        self._store.set_beacons(on)
        self._runtime.send_beacons(on)

    def view(self) -> dict[str, Any]:
        now = self._runtime.beacons
        next_s = None if now.next_ms is None else -(-now.next_ms // 1000)
        return {"on": now.on, "waiting": now.waiting, "next_s": next_s}


__all__ = ["SHORTEST_MS", "Beacons"]
