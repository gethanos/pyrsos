# SPDX-License-Identifier: AGPL-3.0-or-later
"""The sizes and times of ARDOP as a test modem (decision 0121).

The values mirror docs/registry/link-profiles.toml, and a test checks that they do.
The profile exists only in the tests.

A burst is one ARDOP frame of the type 4PSK.200.100: one carrier, one Pyrsos frame.
ARDOP sends the length of the data, so the frame comes out as it went in.
"""

from typing import Final

from pyrsos.link_api import ProfileRef

PROFILE: Final = ProfileRef(0x8003, 1)
MTU: Final = 64
DISCOVERY_MAX: Final = 64
MODE: Final = 0  # the only one
AUDIO_HZ: Final = (1_350, 1_650)  # holds 99% of the power; above the dial on upper sideband
BANDWIDTH_HZ: Final = AUDIO_HZ[1] - AUDIO_HZ[0]
PTT_ON_MS: Final = 50  # silence before the burst, while the radio starts to transmit
BURST_MS: Final = 4_440
ACK_INITIAL_MS: Final = 12_000  # until a round trip was measured
