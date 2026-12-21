# SPDX-License-Identifier: AGPL-3.0-or-later
"""QSY scenarios Q01 to Q03 over PYRSOS_SCENARIO_SEEDS seeds (T6.4): 20 in CI.
Each run checks the scenario's outcome and the invariants listed in
tests/scenarios_qsy.py."""

import pytest

from tests.scenarios_qsy import SCENARIOS, run


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_qsy_scenario(scenario: str) -> None:
    problems = run(scenario)
    assert problems == [], "\n".join(problems[:20])
