# SPDX-License-Identifier: AGPL-3.0-or-later
"""QSY scenarios Q01 to Q05 over PYRSOS_SCENARIO_SEEDS seeds (T6.4, T6.5): 20 in CI.
Each run checks the scenario's outcome and the invariants listed in
tests/scenarios_qsy.py."""

import pytest

from pyrsos.codec.registry import FrameType
from tests.scenarios_qsy import DIAL_HZ, SCENARIOS, WORKING, A, B, Move, instants, losing, run


@pytest.mark.parametrize(
    "cid",
    [
        pytest.param(c, marks=pytest.mark.conformance(c))
        for c in ("Q01", "Q02", "Q03", "Q04", "Q05")
    ],
)
def test_qsy_scenario(cid: str) -> None:
    """Every scenario of one conformance ID: Q04 runs within and beyond the bound."""
    names = [name for name in sorted(SCENARIOS) if name.split()[0] == cid]
    assert names
    problems = [p for name in names for p in run(name)]
    assert problems == [], "\n".join(problems[:20])


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_q01_every_commit_ack_lost_after_the_commit_arrived(seed: int) -> None:
    """Every COMMIT_ACK lost, COMMIT delivered: the responder fixes its instant, the
    initiator sends all its COMMITs, never hears an answer, and both still move."""
    m = Move(seed)
    m.a.port.drop_rx = losing(FrameType.QSY_COMMIT_ACK, 10**6)
    with instants() as fixed:
        moved_at = m.move()
    assert fixed.get(id(m.machine(B)))  # the responder fixed its instant
    assert len(m.w.sent(A, FrameType.QSY_COMMIT, moved_at)) == 4  # all tries spent
    assert m.where() == (WORKING, WORKING)
    m.a.port.drop_rx = None
    assert m.check() == []
    assert m.where() == (DIAL_HZ, DIAL_HZ)  # after the close
