# SPDX-License-Identifier: AGPL-3.0-or-later
"""Recovery under repeated fades, and channel access between stations (T3.7)."""

from dataclasses import replace

import pytest

from pyrsos.sim import PathModel, Simulation
from pyrsos.state import Phase
from pyrsos.transport.runtime import StationRuntime
from tests.scenarios import (
    IM,
    SEEDS,
    START,
    A,
    B,
    C,
    World,
    check_invariants,
    config,
    overlapping_transmissions,
    recovery_budget,
    s09,
)


def test_recovery_stays_within_its_budget_under_repeated_fades() -> None:
    problems = [p for seed in range(1, min(SEEDS, 20) + 1) for p in recovery_budget(seed)]
    assert problems == [], "\n".join(problems[:20])


def _two_callers(seed: int, hear_each_other: bool) -> World:
    w = World(seed, Simulation(seed, PathModel(delay_ms=100)))
    for call in (A, B, C):
        w.add(config(call))
    if not hear_each_other:  # A and C are hidden from each other; both reach B
        w.sim.channel.set_link(A, C, PathModel(loss=1.0))
    w.run(START)
    for _ in range(5):
        ka = w.stations[A].runtime.connect(B, (IM.app,))
        kc = w.stations[C].runtime.connect(B, (IM.app,))
        w.run(120_000)
        w.stations[A].runtime.disconnect(ka)
        w.stations[C].runtime.disconnect(kc)
        w.run(120_000)
    return w


def test_stations_that_hear_each_other_defer_and_hidden_ones_do_not() -> None:
    # Channel access uses the adapter's busy detector (spec 3.5 item 6, 6.2): it
    # avoids collisions between stations that hear each other and cannot help
    # stations hidden from each other. It reduces collisions; it prevents none.
    heard = sum(overlapping_transmissions(_two_callers(s, True), A, C) for s in range(1, 6))
    hidden = sum(overlapping_transmissions(_two_callers(s, False), A, C) for s in range(1, 6))
    assert heard < hidden


def test_simultaneous_close_keeps_every_safety_rule() -> None:
    for seed in range(1, 11):
        w = World(seed, Simulation(seed, PathModel(delay_ms=seed * 70)))
        w.add(config(A))
        w.add(config(B))
        w.run(START)
        key = w.stations[A].runtime.connect(B, (IM.app,))
        w.run(60_000)
        peer = next(iter(w.stations[B].runtime.sessions))
        w.stations[A].runtime.disconnect(key)
        w.stations[B].runtime.disconnect(peer)  # both close at the same moment
        check_invariants(w)
        assert w.problems == [], w.problems
        for call in (A, B):
            assert all(
                s.state.phase is Phase.CLOSED for s in w.stations[call].runtime.sessions.values()
            )


def test_a_session_that_never_settles_is_a_problem_and_a_late_recovery_is_not() -> None:
    # Invariant 1 bounds the time a session may take; it does not forbid that a link
    # is lost just before the end of a run.
    from pyrsos.state import Phase
    from tests.scenarios import check_invariants, config, world

    def ends_in_recovery(settles: bool) -> list[str]:
        w = world(1, config("SV1TEU"), config("QD1ABC"))
        rt = w.stations["SV1TEU"].runtime
        key = rt.connect("QD1ABC")
        w.run(60_000)
        session = rt.sessions[key]
        settled = session.state
        assert settled.phase is Phase.CONNECTED
        lost = replace(settled, phase=Phase.LINK_RECOVERY)
        run, w_ran = w.run, 0

        def run_then_lose(ms: int) -> None:
            nonlocal w_ran
            run(ms)
            w_ran += ms
            session.state = lost if w_ran < 1_860_000 or not settles else settled

        w.run = run_then_lose  # type: ignore[method-assign]
        check_invariants(w)
        return w.problems

    assert ends_in_recovery(settles=True) == []
    assert ends_in_recovery(settles=False) == ["seed 1: SV1TEU session in Phase.LINK_RECOVERY"]


def test_s09_compares_each_callers_own_halves() -> None:
    """In this seed calls of both stations fail, and A and C once choose the same
    half: allowed, since spec 4.2 counts reuse per station and peer."""
    assert s09(1368) == []


def test_s09_reports_a_reused_half(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(StationRuntime, "_fresh_half", lambda self, peer, initiator: 7)
    problems = "\n".join(s09(1))
    for call in (A, C):
        assert f"{call} reused a half with B" in problems
        assert f"B reused a half with {call}" in problems
