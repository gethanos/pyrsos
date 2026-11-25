# SPDX-License-Identifier: AGPL-3.0-or-later
"""Liveness and recovery: spec 8.2, 8.3, 14.4 L01 to L05 (T3.4)."""

import pytest

from pyrsos.codec import LinkProbe, Resume, ResumeAck
from pyrsos.codec.registry import ResumeStatus
from pyrsos.state import Connect, LinkLost, Notify, Phase, RecordsOutstanding
from pyrsos.state.session import RESPONSE_WAIT_MS
from tests.session_pair import IM, SIM, A, B, Pair

KEEPALIVE = 300_000
SILENCE = 3 * KEEPALIVE
BUDGET = 180_000
PASSIVE = 184_000


def first(pair: Pair, station: str, kind: str, after: int = 0) -> int:
    return next(t for t, s, n in pair.notes if s == station and n.kind == kind and t >= after)


@pytest.mark.conformance("L01")
def test_L01_idle_keepalive_and_bounded_loss_detection() -> None:
    pair = Pair(seed=1)
    pair.connect()
    start = pair.now
    pair.run_for(3_600_000)  # an idle hour: probes keep it alive
    probes = [
        t for t, s, f, _ in pair.frames if s == A and isinstance(f.body, LinkProbe) and t > start
    ]
    # One probe per keepalive interval of idle time, counted from the reply (spec 8.2).
    assert len(probes) == 11
    assert all(
        KEEPALIVE <= b - a <= KEEPALIVE + 1_000 for a, b in zip(probes, probes[1:], strict=False)
    )
    assert pair.phase(A) is pair.phase(B) is Phase.CONNECTED
    # The link dies in both directions: each side detects it within a bound.
    dead = pair.now
    pair.cut(A, dead, 10**9)
    pair.cut(B, dead, 10**9)
    pair.run_for(SILENCE + KEEPALIVE)
    lost_a, lost_b = first(pair, A, "link_lost", dead), first(pair, B, "link_lost", dead)
    # A: keepalive, then 3 unanswered probes one response wait apart (spec 8.2).
    assert lost_a - dead <= KEEPALIVE + 3 * RESPONSE_WAIT_MS + 1_000
    # B: no initiator frame for the silence timeout of 3 keepalive intervals.
    assert lost_b - dead <= SILENCE


@pytest.mark.conformance("L02")
def test_L02_short_fade_resumes_the_same_session() -> None:
    pair = Pair(seed=2)
    sid = pair.connect()
    pair.feed(A, RecordsOutstanding(True))  # data in flight: the shorter silence applies
    fade = pair.now + 1_000
    pair.cut(A, fade, fade + 240_000)
    pair.cut(B, fade, fade + 240_000)
    pair.run_until(lambda: "resumed" in pair.kinds(A), 400_000)
    lost = first(pair, A, "link_lost", fade)
    assert lost - fade <= 120_000 + 1_000  # traffic silence (spec 8.2)
    resumes = [t for t, s, f, _ in pair.frames if s == A and isinstance(f.body, Resume)]
    assert resumes and pair.kinds(A).count("resumed") == 1
    assert pair.phase(A) is pair.phase(B) is Phase.CONNECTED
    assert pair.states[A].session_id == pair.states[B].session_id == sid  # preserved
    assert "unconfirmed_records" not in pair.kinds(A)


@pytest.mark.conformance("L03")
def test_L03_restarted_responder_answers_unknown_session_and_a_new_session_follows() -> None:
    pair = Pair(seed=3)
    old = pair.connect()
    pair.restart(B)  # B forgot the session
    pair.run_for(KEEPALIVE + 60_000)  # A probes, gets nothing, sends RESUME
    acks = [f.body for _, s, f, _ in pair.frames if s == B and isinstance(f.body, ResumeAck)]
    assert acks and acks[0] == ResumeAck(old, ResumeStatus.UNKNOWN_SESSION, 0)
    closed = first(pair, A, "unconfirmed_records")
    assert closed - first(pair, A, "link_lost") < 10_000  # at once, not after the budget
    # The application opens a new session; its messages are deduplicated by UID (T5).
    pair.states[A] = type(pair.states[A])()
    pair.feed(A, Connect(B, 99, 0x1111, (SIM,), (IM,)))
    pair.half_b = 0x2222
    pair.run_until(
        lambda: pair.phase(A) is Phase.CONNECTED and pair.phase(B) is Phase.CONNECTED, 60_000
    )
    assert pair.states[A].session_id == 0x11112222 != old


@pytest.mark.conformance("L04")
def test_L04_recovery_budget_exhausted_both_close_in_bounded_time() -> None:
    pair = Pair(seed=4)
    pair.connect()
    pair.feed(A, RecordsOutstanding(True))
    dead = pair.now
    pair.cut(A, dead, 10**9)
    pair.cut(B, dead, 10**9)
    pair.run_for(SILENCE + PASSIVE + 60_000)
    a_lost, b_lost = first(pair, A, "link_lost", dead), first(pair, B, "link_lost", dead)
    a_closed = first(pair, A, "unconfirmed_records", dead)
    b_closed = first(pair, B, "unconfirmed_records", dead)
    assert a_closed - a_lost <= BUDGET + 60_000  # last attempt's wait included
    assert b_closed - b_lost == PASSIVE
    assert pair.phase(A) is pair.phase(B) is Phase.CLOSED
    attempts = [f for t, s, f, _ in pair.frames if s == A and isinstance(f.body, Resume)]
    assert 1 <= len(attempts) <= 8


@pytest.mark.conformance("L05")
def test_L05_one_sided_loss_either_way_returns_without_a_new_session() -> None:
    # Only the responder thinks the link is gone: the next initiator frame, here
    # A's keepalive probe 100 s later, returns it within its passive deadline.
    pair = Pair(seed=5)
    sid = pair.connect()
    pair.run_for(KEEPALIVE - 100_000)
    pair.feed(B, LinkLost())
    assert pair.phase(B) is Phase.LINK_RECOVERY
    pair.run_for(110_000)
    assert pair.phase(B) is Phase.CONNECTED and "resumed" in pair.kinds(B)
    assert pair.states[B].session_id == sid
    # Only the initiator thinks so: the responder answers its RESUME at once.
    pair.feed(A, LinkLost())
    assert pair.phase(A) is Phase.LINK_RECOVERY
    pair.run_for(5_000)
    acks = [f.body for _, s, f, _ in pair.frames if s == B and isinstance(f.body, ResumeAck)]
    assert acks[-1] == ResumeAck(sid, ResumeStatus.RESUMED, 64)
    assert pair.phase(A) is Phase.CONNECTED and pair.states[A].session_id == sid
    assert [n.kind for _, s, n in pair.notes if s == A].count("connected") == 1  # no new session
    assert all(
        not isinstance(n, Notify) or n.kind != "request"
        for _, s, n in pair.notes
        if s == B and _ > 2_000
    )
