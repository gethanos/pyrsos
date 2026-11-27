# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Session ID halves a station used, kept for the stale-frame horizon (spec 4.2).

Spec 4.2 (revision 10): a station MUST NOT reuse a half with the same peer
within the horizon (simulation default 24 h), MUST keep the halves it used
across restarts, and one that cannot MUST NOT open or accept sessions until
the horizon has passed since it started.

The history lives in memory and, given a store, is written through to it.
Ages work without a synchronized clock: each half is stored with its UTC
time when the station has one, and with none otherwise. At start-up a half
with a known time keeps the rest of its horizon; one without is treated as
used at the moment of the restart, which is never too early (decision 0050).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

HALF_REUSE_HORIZON_MS = 24 * 3600 * 1000  # spec 4.2: the stale-frame horizon


class StoreUnavailable(Exception):
    """The persistent store cannot be read or written."""


@dataclass(frozen=True, slots=True)
class UsedHalf:
    peer: str
    initiator: bool  # the half this station chose as initiator, or as responder
    half: int
    utc_s: int | None  # when it was used, if the station knew the time


class HalfStore(Protocol):
    def load_halves(self, since_utc_s: int | None) -> list[UsedHalf]:
        """Halves used since ``since_utc_s`` (all known ones when None),
        including those stored without a time. Raises StoreUnavailable."""
        ...

    def save_half(self, used: UsedHalf) -> None:
        """Writes one used half durably. Raises StoreUnavailable."""


class HalfHistory:
    """Which halves are off limits, per peer and role."""

    def __init__(
        self,
        monotonic_ms: Callable[[], int],
        utc_s: Callable[[], int | None],
        store: HalfStore | None = None,
        horizon_ms: int = HALF_REUSE_HORIZON_MS,
    ) -> None:
        self._mono = monotonic_ms
        self._utc = utc_s
        self._store = store
        self.horizon_ms = horizon_ms
        self._used: dict[tuple[str, bool], dict[int, int]] = {}  # half -> expiry (monotonic)
        self.blocked_until_ms: int | None = None
        self.clock_doubted = False  # stored times ignored at start-up (decision 0052)
        now, utc = monotonic_ms(), utc_s()
        if store is None:
            return
        try:
            loaded = store.load_halves(None)
        except StoreUnavailable:
            # Spec 4.2: no history, so no sessions until the horizon has passed.
            # The store is set aside: from then on the history lives in memory
            # (decision 0050).
            self.blocked_until_ms = now + horizon_ms
            self._store = None
            return
        # A clock ahead of the newest stored time by more than the horizon cannot
        # be told from a station that was off that long; either way the stored
        # times are not trusted, and every half gets a full horizon from now
        # (decision 0052). A clock behind them is already safe: such halves
        # count as just used.
        times = [u.utc_s for u in loaded if u.utc_s is not None]
        trusted = utc is not None and (not times or utc - max(times) <= horizon_ms // 1000)
        self.clock_doubted = utc is not None and not trusted
        for used in loaded:
            left = horizon_ms
            if trusted and used.utc_s is not None and utc is not None:
                left = horizon_ms - max(0, utc - used.utc_s) * 1000
            if left > 0:
                self._used.setdefault((used.peer, used.initiator), {})[used.half] = now + left

    def blocked(self) -> bool:
        """True while sessions must be refused for want of the history."""
        if self.blocked_until_ms is None:
            return False
        if self._mono() >= self.blocked_until_ms:
            self.blocked_until_ms = None
            return False
        return True

    def blocked_for_s(self) -> int:
        if not self.blocked():
            return 0
        assert self.blocked_until_ms is not None
        return -(-(self.blocked_until_ms - self._mono()) // 1000)

    def used(self, peer: str, initiator: bool) -> set[int]:
        now = self._mono()
        halves = self._used.get((peer, initiator), {})
        for half in [h for h, expiry in halves.items() if expiry <= now]:
            del halves[half]
        return set(halves)

    def record(self, peer: str, initiator: bool, half: int) -> None:
        """Marks ``half`` used; written to the store first, so a half that may
        have gone on the air is never forgotten. Raises StoreUnavailable."""
        if self._store is not None:
            self._store.save_half(UsedHalf(peer, initiator, half, self._utc()))
        self._used.setdefault((peer, initiator), {})[half] = self._mono() + self.horizon_ms
