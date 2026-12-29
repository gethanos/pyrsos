# SPDX-License-Identifier: AGPL-3.0-or-later
"""What happened lately, for operators and tests, without growing for as long as a station
runs (decision 0156)."""

from __future__ import annotations

from typing import SupportsIndex, TypeVar

T = TypeVar("T")

LINES = 5_000  # short texts, days of an ordinary station
OUTCOMES = 1_000
RECEIVED = 200  # these hold what was received


class Recent(list[T]):
    """A list that keeps at least the last ``keep`` of what is appended, and never more than
    twice as many. An index into it does not outlast the next append."""

    def __init__(self, keep: int) -> None:
        super().__init__()
        self.keep = keep

    def append(self, item: T) -> None:
        super().append(item)
        if len(self) > 2 * self.keep:
            del self[: -self.keep]

    def __reduce_ex__(self, _: SupportsIndex) -> tuple[type[list[T]], tuple[list[T]]]:
        return list, (list(self),)  # copied and stored as the list it is


__all__ = ["LINES", "OUTCOMES", "RECEIVED", "Recent"]
