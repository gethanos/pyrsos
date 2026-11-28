# SPDX-License-Identifier: AGPL-3.0-or-later
"""Anti-replay window: spec 4.4, W vectors (T1.7)."""

from typing import Any

import pytest

from pyrsos.transport.antireplay import (
    DISCOVERY_IDLE_LIMIT_MS,
    DiscoveryReplay,
    ReplayWindow,
    Verdict,
)
from tests.golden import vectors

A, D, S = Verdict.ACCEPT, Verdict.DUPLICATE, Verdict.STALE


def run(window: int, seqs: list[int], start: ReplayWindow | None = None) -> list[Verdict]:
    w = start or ReplayWindow(window)
    return [w.check(s) for s in seqs]


@pytest.mark.parametrize("vector", vectors()["anti_replay"], ids=lambda v: v["id"])
def test_w_vectors(vector: dict[str, Any]) -> None:
    got = run(vector["window"], vector["sequences"])
    assert [v.value for v in got] == vector["expected"]


def test_first_frame_is_accepted_whatever_its_number() -> None:
    for seq in (0, 1, 32767, 32768, 65535):
        assert run(64, [seq, seq]) == [A, D]


def test_newer_means_less_than_half_the_space_ahead() -> None:
    # spec 4.4 step 3: 0 < d < 32768 is newer; d == 32768 is never newer.
    assert run(64, [0, 32767]) == [A, A]
    assert run(64, [0, 32768]) == [A, S]
    assert run(64, [100, 100 + 32768]) == [A, S]
    assert run(64, [65535, 32766]) == [A, A]  # d = 32767 across the wrap


@pytest.mark.parametrize("window", [32, 64, 1024])
def test_window_edges(window: int) -> None:
    hi = 5000
    # One behind the far edge is still inside: back = window - 1.
    assert run(window, [hi, hi - (window - 1), hi - (window - 1)]) == [A, A, D]
    # back = window is outside: stale, whether or not it was ever seen.
    assert run(window, [hi, hi - window]) == [A, S]
    assert run(window, [hi - window, hi, hi - window]) == [A, A, S]


def test_a_jump_beyond_the_window_forgets_the_old_bits() -> None:
    w = ReplayWindow(32)
    assert run(32, [10, 11, 12], w) == [A, A, A]
    assert run(32, [10 + 32], w) == [A]  # 10 is now exactly at back = 32
    # 10 fell off the window; 11 and 12 are still inside at back 31 and 30.
    assert run(32, [10, 11, 12], w) == [S, D, D]
    w2 = ReplayWindow(32)
    assert run(32, [1, 1000, 999, 1], w2) == [A, A, A, S]


def test_older_but_new_fills_gaps_once() -> None:
    assert run(64, [20, 15, 15, 18, 20, 19]) == [A, A, D, A, D, A]


def test_bitmap_never_holds_more_than_the_window() -> None:
    w = ReplayWindow(32)
    run(32, list(range(0, 4000, 3)), w)
    assert w.bitmap < 1 << 32


def test_limits() -> None:
    for bad in (31, 1025, 0):
        with pytest.raises(ValueError, match="window"):
            ReplayWindow(bad)
    w = ReplayWindow(64)
    for bad in (-1, 65536):
        with pytest.raises(ValueError, match="16 bits"):
            w.check(bad)


# ---------------------------------------------------------------- discovery


def test_discovery_keeps_one_space_per_source() -> None:
    r = DiscoveryReplay(64)
    assert r.check("SV1TEU", 100, 0) is A
    assert r.check("QD1ABC", 100, 0) is A  # same number, other source
    assert r.check("SV1TEU", 100, 1) is D
    assert r.check("QD1ABC", 40000, 1) is S  # more than half the space behind 100
    assert len(r) == 2


def test_discovery_forgets_a_source_after_the_idle_limit() -> None:
    r = DiscoveryReplay(64, idle_limit_ms=1000)
    assert r.check("SV1TEU", 5000, 0) is A
    assert r.check("SV1TEU", 5000, 999) is D
    # A restarted station picks a new random start that looks stale (4.4)...
    assert r.check("SV1TEU", 10, 999) is S
    # ...but once the idle limit has passed since the last accepted frame,
    # the source is forgotten and the new start is accepted.
    assert r.check("SV1TEU", 10, 1000) is A
    assert r.check("SV1TEU", 65446, 1000) is S  # 100 behind the new start


def test_only_accepted_frames_keep_a_source_alive() -> None:
    r = DiscoveryReplay(64, idle_limit_ms=1000)
    r.check("SV1TEU", 7, 0)
    assert r.check("SV1TEU", 7, 900) is D  # a duplicate does not refresh
    assert r.check("SV1TEU", 7, 1000) is A  # idle since 0: forgotten
    assert r.check("SV1TEU", 8, 1999) is A  # accepted at 1000, refreshes
    assert r.check("SV1TEU", 8, 2500) is D


def test_expire_drops_idle_sources_only() -> None:
    r = DiscoveryReplay(64, idle_limit_ms=1000)
    r.check("SV1TEU", 1, 0)
    r.check("QD1ABC", 1, 500)
    r.expire(999)
    assert len(r) == 2
    r.expire(1000)
    assert len(r) == 1
    assert r.check("QD1ABC", 1, 1000) is D
    r.expire(1500)
    assert len(r) == 0


def test_discovery_defaults_and_limits() -> None:
    assert DiscoveryReplay(64).idle_limit_ms == DISCOVERY_IDLE_LIMIT_MS == 120_000
    with pytest.raises(ValueError, match="idle limit"):
        DiscoveryReplay(64, idle_limit_ms=0)
    with pytest.raises(ValueError, match="window"):
        DiscoveryReplay(16)
