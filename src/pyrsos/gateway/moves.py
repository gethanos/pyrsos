# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the operator says when another station asks for a QSY (decision 0170).

Another station may ask this one to move with it. The operator decides, and may go
anywhere. With his leave the station goes by itself, but only inside the band it is on;
everything else is still a question to him.
"""

from __future__ import annotations

from pyrsos.gateway.store import Store
from pyrsos.transport.runtime import StationRuntime

# The amateur bands as wide as they are anywhere, Hz. They say only where a station goes
# without asking, and nothing about where its operator may go or what his licence permits.
BANDS: tuple[tuple[int, int], ...] = (
    (1_800_000, 2_000_000),
    (3_500_000, 4_000_000),
    (5_250_000, 5_450_000),
    (7_000_000, 7_300_000),
    (10_100_000, 10_150_000),
    (14_000_000, 14_350_000),
    (18_068_000, 18_168_000),
    (21_000_000, 21_450_000),
    (24_890_000, 24_990_000),
    (28_000_000, 29_700_000),
    (50_000_000, 54_000_000),
    (144_000_000, 148_000_000),
    (430_000_000, 440_000_000),
)
NARROW = (10_100_000, 10_150_000)  # where the signal has to be narrow (decision 0137)


def is_narrow(dial_hz: int) -> bool:
    return NARROW[0] <= dial_hz <= NARROW[1]


class Moves:
    """The operator's choice holds over a restart. Until he makes one, he is asked."""

    def __init__(self, runtime: StationRuntime, store: Store) -> None:
        self._runtime, self._store = runtime, store
        runtime.moves_by_itself = store.moves_by_itself()

    @property
    def by_itself(self) -> bool:
        return self._runtime.moves_by_itself

    def choose(self, by_itself: bool) -> None:
        """Nothing changes if the store fails."""
        self._store.set_moves_by_itself(by_itself)
        self._runtime.moves_by_itself = by_itself

    def asked_hz(self, key: int) -> list[int]:
        """Where the peer of session ``key`` asks to go, best first; empty: no question
        waits for the operator."""
        return [candidate.dial_hz for candidate in self._runtime.asked(key)]

    def answer(self, key: int, dial_hz: int | None) -> bool:
        """The operator goes to ``dial_hz``, one of ``asked_hz``, or stays, None. False:
        that is not, or no longer, asked."""
        asked = self.asked_hz(key)
        if not asked or (dial_hz is not None and dial_hz not in asked):
            return False
        self._runtime.answer_move(key, None if dial_hz is None else asked.index(dial_hz))
        return True


__all__ = ["BANDS", "Moves", "is_narrow"]
