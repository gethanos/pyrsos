# SPDX-License-Identifier: AGPL-3.0-or-later
"""Presence of other stations (spec 6.2; T3.2).

Presence is derived, never declared: any valid frame from a station
refreshes it, a beacon also sets its TTL, and only a completed two-way
exchange marks a station reachable. A station is recent within its TTL,
stale after it, and forgotten after the retention time.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field

DEFAULT_TTL_S = 300  # TTL assumed until the station's own beacon is heard
RETENTION_MS = 24 * 3600 * 1000  # how long a stale station is still listed


class Presence(enum.Enum):
    RECENT = "recent"
    STALE = "stale"
    EXPIRED = "expired"  # retention exceeded, or never heard


@dataclass(slots=True)
class _Seen:
    last_ms: int
    ttl_ms: int
    reachable: bool = False


@dataclass(slots=True)
class PresenceTable:
    default_ttl_s: int = DEFAULT_TTL_S
    retention_ms: int = RETENTION_MS
    _stations: dict[str, _Seen] = field(default_factory=dict, repr=False)

    def heard(self, callsign: str, now_ms: int, beacon_ttl_s: int | None = None) -> None:
        """A valid frame from ``callsign``; a beacon also gives its TTL."""
        seen = self._stations.get(callsign)
        if seen is None:
            seen = self._stations[callsign] = _Seen(now_ms, self.default_ttl_s * 1000)
        seen.last_ms = max(seen.last_ms, now_ms)
        if beacon_ttl_s is not None:
            seen.ttl_ms = beacon_ttl_s * 1000

    def exchanged(self, callsign: str, now_ms: int) -> None:
        """A completed two-way exchange with ``callsign``: it is reachable."""
        self.heard(callsign, now_ms)
        self._stations[callsign].reachable = True

    def presence(self, callsign: str, now_ms: int) -> Presence:
        seen = self._stations.get(callsign)
        if seen is None or now_ms - seen.last_ms >= self.retention_ms:
            return Presence.EXPIRED
        return Presence.RECENT if now_ms - seen.last_ms < seen.ttl_ms else Presence.STALE

    def reachable(self, callsign: str, now_ms: int) -> bool:
        seen = self._stations.get(callsign)
        return (
            seen is not None
            and seen.reachable
            and self.presence(callsign, now_ms) is not Presence.EXPIRED
        )

    def recent(self, now_ms: int) -> list[str]:
        """Recent stations in callsign order; their count is N - 1 for beacons (6.2)."""
        return sorted(c for c in self._stations if self.presence(c, now_ms) is Presence.RECENT)

    def expire(self, now_ms: int) -> None:
        """Forgets stations past retention, so memory follows the stations heard."""
        for c in [c for c in self._stations if self.presence(c, now_ms) is Presence.EXPIRED]:
            del self._stations[c]

    def __len__(self) -> int:
        return len(self._stations)
