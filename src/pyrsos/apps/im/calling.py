# SPDX-License-Identifier: AGPL-3.0-or-later
"""The calling frequencies of Pyrsos-IM (decision 0132).

Two stations hear each other only on the same frequency, so Pyrsos-IM proposes one for
each band as a place to meet. They are proposals and no limits: the operator may work on
any other (decision 0127), and another application proposes its own. They have not been
tried on the air yet.

On 30 m the signal has to be narrow, so the modem keeps to its narrow modes there.
"""

from typing import NamedTuple


class Calling(NamedTuple):
    band: str
    frequency_hz: int  # of the dial, on upper sideband
    narrow_only: bool = False


CALLING = (
    Calling("160 m", 1_846_000),
    Calling("80 m", 3_606_000),
    Calling("60 m", 5_354_000),
    Calling("40 m", 7_116_000),
    Calling("30 m", 10_129_500, narrow_only=True),
    Calling("20 m", 14_113_000),
    Calling("17 m", 18_112_000),
    Calling("15 m", 21_112_000),
    Calling("12 m", 24_932_000),
    Calling("10 m", 28_303_000),
)

APART_HZ = 3_000  # of dials: closer than this, one signal reaches into the other


def on_calling(dial_hz: int) -> bool:
    """Whether a signal at ``dial_hz`` is on a calling frequency, or reaches into it."""
    return any(abs(dial_hz - c.frequency_hz) < APART_HZ for c in CALLING)


__all__ = ["APART_HZ", "CALLING", "Calling", "on_calling"]
