# SPDX-License-Identifier: AGPL-3.0-or-later
"""For how long each app may keep the radio transmitting (decision 0168, points 17 to 20).

An app has ``ALLOWED_MS`` in any ``WINDOW_MS``. What it used counts for that long after it, and
so does what the operator allowed it more. Both are kept in the store: a restart gives an app
nothing. What was used at a time that nobody knows counts as used just now.
"""

from __future__ import annotations

import logging
from typing import NamedTuple

from pyrsos.codec.clock import Clock
from pyrsos.gateway.logs import LOGGER
from pyrsos.gateway.store import Store, StoreFailed

WINDOW_MS = 60 * 60_000
ALLOWED_MS = 5 * 60_000

log = logging.getLogger(LOGGER)


class _Used(NamedTuple):
    until: int  # by the station's clock: then it does not count any more
    ms: int  # below zero: allowed more


class Airtime:
    def __init__(self, store: Store, clock: Clock) -> None:
        self.store, self.clock = store, clock
        self._used: dict[int, list[_Used]] = {}
        now, utc = clock.monotonic_ms(), clock.utc_s()
        for app, at, ms in store.app_air():
            known = utc is not None and at is not None and at <= utc
            age_ms = (utc - at) * 1_000 if known and utc is not None and at is not None else 0
            if age_ms < WINDOW_MS and (known or ms > 0):
                self._used.setdefault(app, []).append(_Used(now - age_ms + WINDOW_MS, ms))

    def add(self, app: int, ms: int) -> None:
        """``app`` was on the air for ``ms``."""
        utc = self.clock.utc_s()
        self._used.setdefault(app, []).append(_Used(self.clock.monotonic_ms() + WINDOW_MS, ms))
        try:
            before = 0 if utc is None else utc - WINDOW_MS // 1_000
            self.store.app_air_add(app, utc, ms, before)
        except StoreFailed as e:  # it counts all the same, until a restart
            log.error("the time an app was on the air is not kept: %s", e)

    def allow_more(self, app: int) -> None:
        """The operator gives ``app`` as much again, for as long as what it uses counts."""
        self.add(app, -ALLOWED_MS)

    def left_ms(self, app: int, at: int | None = None) -> int:
        """What ``app`` may use at ``at`` by the station's clock, or now."""
        at = self.clock.monotonic_ms() if at is None else at
        kept = [u for u in self._used.get(app, []) if u.until > self.clock.monotonic_ms()]
        self._used[app] = kept
        return max(0, ALLOWED_MS - sum(u.ms for u in kept if u.until > at))

    def free_at(self, app: int, need_ms: int) -> int | None:
        """When ``app`` may use ``need_ms`` at once, if it uses nothing until then; None:
        never, unless it is allowed more."""
        now = self.clock.monotonic_ms()
        times = sorted({now, *(u.until for u in self._used.get(app, []) if u.until > now)})
        return next((at for at in times if self.left_ms(app, at) >= need_ms), None)
