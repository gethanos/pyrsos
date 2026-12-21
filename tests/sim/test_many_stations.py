# SPDX-License-Identifier: AGPL-3.0-or-later
"""Twelve stations on one channel, each seed run with and without QSY (T6.6):
PYRSOS_SCENARIO_SEEDS seeds, 20 in CI. What each run checks is in
tests/scenarios_many.py."""

import pytest

from tests.scenarios_many import SEEDS, run


@pytest.mark.parametrize("qsy", [False, True], ids=["without QSY", "with QSY"])
def test_many_stations(qsy: bool) -> None:
    problems = [p for seed in range(1, SEEDS + 1) for p in run(seed, qsy)]
    assert problems == [], "\n".join(problems[:20])
