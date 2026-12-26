# SPDX-License-Identifier: AGPL-3.0-or-later
"""Calls from other stations: who answers them, and which were missed (decision 0139).

A call waits for the operator for a minute (spec 9.4), or the station answers it by
itself if he wants that. A call that ends without contact, and that he did not decline,
is a missed one. It is kept until he dismisses it or the two stations are connected.
"""

from __future__ import annotations

import logging

from pyrsos.gateway.logs import LOGGER
from pyrsos.gateway.store import MissedCall, Store, StoreFailed
from pyrsos.state.session import Phase
from pyrsos.transport.runtime import StationRuntime

log = logging.getLogger(LOGGER)


class Calls:
    """What the operator chose holds over a restart. Until he does, the station answers
    as it is configured."""

    def __init__(self, runtime: StationRuntime, store: Store) -> None:
        self._runtime, self._store = runtime, store
        automatic, self.ring = store.answering()
        if automatic is not None:
            runtime.answer_calls(automatic)
        self._settled: set[int] = set()  # no missed call, or on the list already
        runtime.on_session_event(self._heard)

    @property
    def automatic(self) -> bool:
        return self._runtime.cfg.auto_accept

    def choose(self, automatic: bool | None = None, ring: bool | None = None) -> None:
        """What is None stays as it is. Nothing changes if the store fails."""
        automatic = self.automatic if automatic is None else automatic
        ring = self.ring if ring is None else ring
        self._store.set_answering(automatic, ring)
        self._runtime.answer_calls(automatic)
        self.ring = ring

    def waits(self, key: int) -> bool:
        """Session ``key`` is a call that waits for the operator's answer."""
        session = self._runtime.sessions.get(key)
        return session is not None and session.state.phase is Phase.REQUEST_RECEIVED

    def accept(self, key: int) -> None:
        self._runtime.decide(key, accept=True)

    def end(self, key: int) -> None:
        """The operator ends session ``key``, or declines the call it is."""
        self._settle(key)
        self._runtime.disconnect(key)

    def missed(self) -> list[MissedCall]:
        return self._store.missed_calls()

    def dismiss(self, peer: str) -> bool:
        return self._store.forget_missed_call(peer)

    def _settle(self, key: int) -> None:
        self._settled = {k for k in self._settled if k in self._runtime.sessions} | {key}

    def _heard(self, key: int | None, kind: str) -> None:
        session = None if key is None else self._runtime.sessions.get(key)
        if session is None or key is None:
            return
        try:
            if kind == "connected":
                self._settle(key)
                self._store.forget_missed_call(session.peer)
            elif kind in ("declined", "closed") and session.responder and key not in self._settled:
                self._settle(key)
                log.info("missed a call from %s", session.peer)
                self._store.add_missed_call(session.peer, self._runtime.clock.utc_s())
        except StoreFailed:  # the session goes on; the list is only for the operator
            log.warning("the store failed: the list of missed calls is not up to date")
