# SPDX-License-Identifier: AGPL-3.0-or-later
"""Conformance test K05 of spec 14.4: adapter swap (T7.6; decision 0117).

The station tests of this directory build their stations with
``tests.sim_runtime.runtime_station``. They run on Pyrsos-SIM here and, with
PYRSOS_STATIONS=modem, on Pyrsos-DATAC in a CI job of their own. This one always runs
on a real modem, Pyrsos-DATAC unless PYRSOS_STATIONS=ardop: the two whole gateways of
the M5 scenario, their messages sent through the REST API, over a fading channel."""

import os
from pathlib import Path

import pytest

pytest.importorskip("numpy")

from pyrsos.sim.audio import DISTURBED, MODERATE
from tests.ardop import needs_ardop
from tests.codec2 import needs_codec2
from tests.scenarios_m5 import run_one
from tests.sim_runtime import on_the_modem, the_modem

SEEDS = int(os.environ.get("PYRSOS_SCENARIO_SEEDS", "1")) if on_the_modem() else 1
needs_the_modem = needs_ardop if os.environ.get("PYRSOS_STATIONS") == "ardop" else needs_codec2
CHANNELS = ((MODERATE, 4.0), (DISTURBED, 8.0), (MODERATE, 8.0), (DISTURBED, 4.0))  # and dB


@needs_the_modem
@pytest.mark.conformance("K05")
@pytest.mark.timeout(900)  # the modem hears about an hour of sound
@pytest.mark.parametrize("seed", range(1, SEEDS + 1))
def test_K05_messages_arrive_once_over_the_other_adapter(tmp_path: Path, seed: int) -> None:
    # A link lost for six minutes, lost bursts, and both gateways stopped dead and
    # started again; then a quiet half hour.
    fading, snr_db = CHANNELS[(seed - 1) % len(CHANNELS)]
    with the_modem(multipath=fading):
        problems = run_one(
            seed,
            tmp_path,
            snr_db,
            lives=1,
            minutes=(10, 15),
            last_minutes=30,
            outage_minutes=6,
        )
    assert problems == []
