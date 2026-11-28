# SPDX-License-Identifier: AGPL-3.0-or-later
"""Gate M5: two whole gateways end to end over Pyrsos-SIM (T5.9).

PYRSOS_SCENARIO_SEEDS runs of tests/scenarios_m5.py: 5 in CI, 200 nightly and
for the gate (decision 0065).
"""

from tests.scenarios_m5 import run


def test_two_gateways_end_to_end_keep_every_promise() -> None:
    problems = run()
    assert problems == [], "\n".join(problems[:20])
