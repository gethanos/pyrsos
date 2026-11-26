# SPDX-License-Identifier: AGPL-3.0-or-later
"""Seeds that once failed a session scenario stay as regression tests (decision 0046).

S06 and S07 on these seeds: every request of both stations collides up to the
retry limit, a clean bounded failure the scenario now recognises. S09 on 1338: a
setup withdrawn while unanswered went on to connect and stayed open for ever.
"""

import pytest

from tests.scenarios import run


@pytest.mark.parametrize(
    ("scenario", "seed"),
    [
        ("S06", 322),
        ("S06", 8131),
        ("S06", 36170),
        ("S07", 322),
        ("S07", 2800),
        ("S07", 6089),
        ("S07", 24847),
        ("S07", 36170),
        ("S09", 1338),
    ],
)
def test_once_failing_seed(scenario: str, seed: int) -> None:
    assert run(scenario, [seed]) == []
