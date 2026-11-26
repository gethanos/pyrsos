# SPDX-License-Identifier: AGPL-3.0-or-later
"""The M4 record scenario over many seeds (T4.9): PYRSOS_SCENARIO_SEEDS seeds,
20 in CI and 2,000 nightly and for the M4 gate. Each run checks invariants 1 to
3, 5 to 7, 9 and 10 (tests/scenarios_records.py)."""

from tests.scenarios_records import run


def test_records_both_ways_over_an_impaired_channel_keep_every_invariant() -> None:
    problems = run()
    assert problems == [], "\n".join(problems[:20])
