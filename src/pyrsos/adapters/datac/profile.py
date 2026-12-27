# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pyrsos-DATAC link profile 0x0001 v1 (docs/profiles/pyrsos-datac.md; T7.3).

The values mirror docs/registry/link-profiles.toml, and tests check that they
agree with it, with the document and with the waveform. The profile is registered
(decision 0142), and its version 1 is settled with the field tests. It is not
tested on RF: until field testing is complete, its use there is for testing.
"""

from dataclasses import dataclass
from typing import Final

from pyrsos.adapters.datac.codec2 import DatacMode
from pyrsos.link_api import ProfileRef

PROFILE: Final = ProfileRef(0x0001, 1)
MTU: Final = 124
DISCOVERY_MAX: Final = 124
BLOCKS_PER_BURST: Final = 1
ANTI_REPLAY_WINDOW: Final = 64
ACK_INITIAL_MS: Final = 10_000  # until a round trip was measured
ROBUST_MODE: Final = 0
# What stands for the robust mode (spec 11.2), the shortest burst first: the same
# carriers and at least as reliable, for fewer bytes (decision 0136).
ROBUST_BURSTS: Final = (5, 4, ROBUST_MODE)
# The same where only a narrow signal is permitted (decision 0137). A frame that the last
# of them does not hold goes in parts, in bursts that follow one another.
NARROW_BURSTS: Final = (3, 2)
NARROW_MODE: Final = 2
NARROW_FRAGMENT: Final = 103  # the longest frame in two parts, which records are cut to there
LADDER: Final = (ROBUST_MODE, 1)  # what rate control chooses from (profile section 6)
MAX_PARTS: Final = 3  # of a frame of the MTU
PTT_ON_MS: Final = 50  # silence before the burst, while the radio starts to transmit


@dataclass(frozen=True, slots=True)
class Mode:
    """One mode: its waveform, and what a burst of it takes."""

    waveform: DatacMode
    burst_ms: int
    audio_hz: tuple[int, int]  # holds 99% of the power; above the dial on upper sideband

    @property
    def bandwidth_hz(self) -> int:
        low, high = self.audio_hz
        return high - low


MODES: Final = {
    0: Mode(DatacMode.DATAC3, 3_410, (1_100, 1_900)),
    1: Mode(DatacMode.DATAC1, 4_400, (650, 2_350)),
    2: Mode(DatacMode.DATAC4, 5_390, (1_300, 1_650)),
    3: Mode(DatacMode.N30, 2_970, (1_300, 1_650)),
    4: Mode(DatacMode.C54, 2_530, (1_100, 1_900)),
    5: Mode(DatacMode.C30, 1_430, (1_100, 1_900)),
}
