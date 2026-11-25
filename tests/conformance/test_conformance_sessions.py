# SPDX-License-Identifier: AGPL-3.0-or-later
"""Session conformance S01 to S10 over many seeds, with invariants (spec 14.3, 14.4; T3.7).

PYRSOS_SCENARIO_SEEDS seeds per scenario: 20 in CI, 2,000 nightly and for
the M3 gate. Every run also checks invariants 1, 2, 5, 6 and 7.
"""

import pytest

from tests.scenarios import run


def _assert_clean(scenario: str) -> None:
    problems = run(scenario)
    assert problems == [], "\n".join(problems[:20])


@pytest.mark.conformance("S01")
def test_S01_normal_setup() -> None:
    _assert_clean("S01")


@pytest.mark.conformance("S02")
def test_S02_lost_accept() -> None:
    _assert_clean("S02")


@pytest.mark.conformance("S03")
def test_S03_lost_first_initiator_frame() -> None:
    _assert_clean("S03")


@pytest.mark.conformance("S04")
def test_S04_no_common_link_profile() -> None:
    _assert_clean("S04")


@pytest.mark.conformance("S05")
def test_S05_accept_selecting_an_unoffered_profile() -> None:
    _assert_clean("S05")


@pytest.mark.conformance("S06")
def test_S06_glare_both_heard() -> None:
    _assert_clean("S06")


@pytest.mark.conformance("S07")
def test_S07_glare_collision() -> None:
    _assert_clean("S07")


@pytest.mark.conformance("S08")
def test_S08_busy_station() -> None:
    _assert_clean("S08")


@pytest.mark.conformance("S09")
def test_S09_session_id_halves() -> None:
    _assert_clean("S09")


@pytest.mark.conformance("S10")
def test_S10_channels_partly_accepted() -> None:
    _assert_clean("S10")
