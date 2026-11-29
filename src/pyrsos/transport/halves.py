# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Session ID halves a station used, kept for the stale-frame horizon (spec 4.2).

Spec 4.2 (revision 10): a station MUST NOT reuse a half with the same peer
within the horizon (simulation default 24 h), MUST keep the halves it used
across restarts, and one that cannot MUST NOT open or accept sessions until
the horizon has passed since it started.

The quarantine is a runtime safety interval, measured only on the monotonic
clock of a running gateway (decision 0053): a stored half is unavailable until
it has spent the whole horizon in a running gateway after being loaded into it.
Every load gives every stored half a fresh deadline, now plus the horizon; the
deadline itself is never stored. A half leaves the store only when its deadline
passes in a running gateway. The UTC time stored with a half is diagnostic only
and decides nothing, so no clock error, jump or absence can release a half
early: time while the gateway is off never counts.
"""

from __future__ import annotations

import contextlib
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
    utc_s: int | None  # when it was used, if known: for diagnosis only (decision 0053)


class HalfStore(Protocol):
    def load_halves(self, since_utc_s: int | None) -> list[UsedHalf]:
        """Halves used since ``since_utc_s`` (all known ones when None),
        including those stored without a time. Raises StoreUnavailable."""
        ...

    def save_half(self, used: UsedHalf) -> None:
        """Writes one used half durably. Raises StoreUnavailable."""

    def delete_half(self, used: UsedHalf) -> None:
        """Removes a half whose horizon has passed. Raises StoreUnavailable."""


class HalfHistory:
    """Which halves are off limits, per peer and role."""

    def __init__(
        self,
        monotonic_ms: Callable[[], int],
        utc_s: Callable[[], int | None],
        store: HalfStore | None = None,
        horizon_ms: int = HALF_REUSE_HORIZON_MS,
        *,
        first_run: bool = False,
    ) -> None:
        """With no store, the history cannot outlive this run, so spec 4.2 applies:
        no sessions until the horizon has passed since start, whether opened or
        accepted (decision 0080). ``first_run`` is for a station that provably has
        no earlier life, such as a simulated one, whose whole life this history
        covers; nothing else may claim it."""
        self._mono = monotonic_ms
        self._utc = utc_s
        self._store = store
        self.horizon_ms = horizon_ms
        self._used: dict[tuple[str, bool], dict[int, int]] = {}  # half -> expiry (monotonic)
        self.blocked_until_ms: int | None = None
        now = monotonic_ms()
        if store is None:
            if not first_run:
                self.blocked_until_ms = now + horizon_ms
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
        # Every stored half, whatever its stored time says: a full horizon from now.
        for used in loaded:
            self._used.setdefault((used.peer, used.initiator), {})[used.half] = now + horizon_ms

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
        self.sweep()
        return set(self._used.get((peer, initiator), {}))

    def sweep(self) -> None:
        """Releases every half whose deadline has passed in this running gateway,
        and deletes it from the store. A half the store cannot delete stays in
        memory as free and in the store as used, which is only conservative."""
        now = self._mono()
        for (peer, initiator), halves in self._used.items():
            for half in [h for h, deadline in halves.items() if deadline <= now]:
                del halves[half]
                if self._store is not None:
                    with contextlib.suppress(StoreUnavailable):
                        self._store.delete_half(UsedHalf(peer, initiator, half, None))

    def record(self, peer: str, initiator: bool, half: int) -> None:
        """Marks ``half`` used; written to the store first, so a half that may
        have gone on the air is never forgotten. Raises StoreUnavailable."""
        if self._store is not None:
            self._store.save_half(UsedHalf(peer, initiator, half, self._utc()))
        self._used.setdefault((peer, initiator), {})[half] = self._mono() + self.horizon_ms
