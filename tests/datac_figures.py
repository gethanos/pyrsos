# SPDX-License-Identifier: AGPL-3.0-or-later
"""The measured figures of Pyrsos-DATAC for the model of the modem (decision 0123):
``tests/data/datac-figures.json``, written by ``tools/modem_figures.py``."""

import json
from pathlib import Path

from pyrsos.sim.modemmodel import ModemFigures

FILE = Path(__file__).parent / "data" / "datac-figures.json"
_COUNTS = json.loads(FILE.read_text())

STEADY = ModemFigures.of_counts(_COUNTS, fading=False)
FADING = ModemFigures.of_counts(_COUNTS, fading=True)

__all__ = ["FADING", "FILE", "STEADY"]
