# SPDX-License-Identifier: AGPL-3.0-or-later
"""The station's own beacons, by which others see that it is there (decision 0148).

They are off until the operator turns them on, since the station then transmits by itself.
"""

from __future__ import annotations

import logging
from typing import Any

from pyrsos.gateway.store import Store, StoreFailed
from pyrsos.transport.runtime import StationRuntime

log = logging.getLogger("pyrsos.gateway")

SHORTEST_MS = 600_000  # between two beacons of a station on a real radio


class Beacons:
    """What the operator chose holds over a restart. Until he does, the station beacons
    as it is configured. When the last one was on the air is kept too, so that a restart
    does not bring the next one nearer."""

    def __init__(self, runtime: StationRuntime, store: Store) -> None:
        self._runtime, self._store = runtime, store
        runtime.say_place(store.locator())
        chosen = store.beacons()
        if chosen is not None:
            runtime.send_beacons(chosen, self._not_before_ms())
        runtime.on_beacon(self._sent)

    def _not_before_ms(self) -> int:
        """When the shortest time since the last beacon is over, on the station's clock.
        That is never further away than all of it, since the computer's clock may have been
        wrong then or be wrong now."""
        last, now = self._store.last_beacon(), self._runtime.clock.utc_s()
        if last is None or now is None:
            return 0
        return self._runtime.now() + SHORTEST_MS - max(0, now - last) * 1000

    def _sent(self) -> None:
        try:
            self._store.set_last_beacon(self._runtime.clock.utc_s())
        except StoreFailed:  # it matters only after a restart
            log.warning("the store failed: the time of the last beacon is not kept")

    def choose(self, on: bool) -> None:
        """Nothing changes if the store fails."""
        not_before_ms = self._not_before_ms()
        self._store.set_beacons(on)
        self._runtime.send_beacons(on, not_before_ms)

    def say_place(self, locator: str | None) -> None:
        """Where the station is, which its beacons say from now on (decision 0171); None:
        they do not. Nothing changes if the store fails."""
        self._store.set_locator(locator)
        self._runtime.say_place(locator)

    def view(self) -> dict[str, Any]:
        now = self._runtime.beacons
        next_s = None if now.next_ms is None else -(-now.next_ms // 1000)
        return {
            "on": now.on,
            "waiting": now.waiting,
            "missed": now.missed,
            "next_s": next_s,
            "last": self._store.last_beacon(),
            "locator": self._store.locator(),
        }


__all__ = ["SHORTEST_MS", "Beacons"]
