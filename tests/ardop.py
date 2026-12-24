# SPDX-License-Identifier: AGPL-3.0-or-later
"""ARDOP as the modem of the test stations (decision 0121). Tests that need its library
skip where it is missing, except where PYRSOS_REQUIRE_ARDOP is set, as in the nightly:
there a missing library fails them."""

import os

import pytest

from pyrsos.adapters.ardop import profile
from pyrsos.adapters.ardop.adapter import ArdopAdapter
from pyrsos.adapters.ardop.modem import library_path
from pyrsos.demo.modemstation import Modem

REQUIRED = os.environ.get("PYRSOS_REQUIRE_ARDOP") == "1"

needs_ardop = pytest.mark.skipif(
    library_path() is None and not REQUIRED, reason="the ARDOP library is not built"
)

# A receiver that took the middle of a burst for the start of another waits for the end
# of that one; until then its channel is busy.
ARDOP = Modem(
    profile.PROFILE,
    ArdopAdapter,
    {profile.MODE: profile.AUDIO_HZ},
    profile.PTT_ON_MS + profile.BURST_MS,
    tail_ms=profile.BURST_MS + 1_000,
)
