# SPDX-License-Identifier: AGPL-3.0-or-later
"""The numbers of a station's discovery frames (spec 4.4; decision 0161).

A station goes on after a restart from a number it has not used yet, so that whoever
heard it shortly before takes its next frame for a new one. The store is told ahead, a
block at a time: what it holds is beyond every number used, however the program ended. A store
that fails meanwhile keeps no frame back, so more numbers may be used than it was told of: a
restart begins beyond those too.
A station that cannot go on starts anywhere, and is silent for the discovery idle limit.
"""

from __future__ import annotations

import random
from typing import Protocol

from pyrsos.transport.halves import StoreUnavailable

SEQUENCE_SPACE = 65536
BLOCK = 64  # numbers taken from the store at a time: some may never be used
# By a restart: frames that a run may send after its store has failed. Small enough that a hundred
# starts within the discovery idle limit still count as newer.
SKIPPED = 256


class SequenceStore(Protocol):
    def discovery_sequence(self) -> int | None:
        """What was kept last; None: nothing yet. Raises StoreUnavailable."""
        ...

    def keep_discovery_sequence(self, sequence: int) -> None:
        """Keeps it durably. Raises StoreUnavailable."""


class DiscoverySequence:
    def __init__(self, rng: random.Random, store: SequenceStore | None = None) -> None:
        self._store = store
        self._left = 0  # numbers that may still be used before the store is told
        kept = None
        self.goes_on = store is not None  # no silence is needed
        if store is not None:
            try:
                kept = store.discovery_sequence()
            except StoreUnavailable:
                self.goes_on = False
        self._next = rng.randrange(SEQUENCE_SPACE)
        if kept is not None:
            self._next = (kept + SKIPPED) % SEQUENCE_SPACE
        if self.goes_on and not self._reserve():
            self.goes_on = False

    def _reserve(self) -> bool:
        if self._store is None:
            return False
        try:
            self._store.keep_discovery_sequence((self._next + BLOCK) % SEQUENCE_SPACE)
        except StoreUnavailable:
            return False  # asked again with the next frame
        self._left = BLOCK
        return True

    def take(self) -> int:
        """The number of the next frame. A store that fails does not keep it back."""
        if not self._left:
            self._reserve()
        taken, self._next = self._next, (self._next + 1) % SEQUENCE_SPACE
        self._left = max(0, self._left - 1)
        return taken


__all__ = ["BLOCK", "SEQUENCE_SPACE", "DiscoverySequence", "SequenceStore"]
