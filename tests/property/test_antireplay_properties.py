# SPDX-License-Identifier: AGPL-3.0-or-later
"""Anti-replay window against an independent model of spec 4.4 (T1.7)."""

from hypothesis import given
from hypothesis import strategies as st

from pyrsos.transport.antireplay import ReplayWindow, Verdict

windows = st.sampled_from([32, 64, 100, 1024])


def model(window: int, seqs: list[int]) -> list[Verdict]:
    """Spec 4.4 with a plain set of recently accepted numbers instead of a bitmap."""
    highest: int | None = None
    seen: set[int] = set()
    out = []
    for s in seqs:
        if highest is None:
            highest, seen = s, {s}
            out.append(Verdict.ACCEPT)
            continue
        d = (s - highest) % 65536
        back = (highest - s) % 65536
        if 0 < d < 32768:
            highest = s
            seen = {x for x in seen | {s} if (highest - x) % 65536 < window}
            out.append(Verdict.ACCEPT)
        elif d == 0 or (back < window and s in seen):
            out.append(Verdict.DUPLICATE)
        elif back < window:
            seen.add(s)
            out.append(Verdict.ACCEPT)
        else:
            out.append(Verdict.STALE)
    return out


@st.composite
def nearby(draw: st.DrawFn) -> list[int]:
    """Sequence numbers clustered around a random start, crossing the wrap often."""
    start = draw(st.integers(0, 65535))
    steps = draw(st.lists(st.integers(-1200, 1200), max_size=60))
    return [(start + k) % 65536 for k in steps]


@given(windows, st.one_of(nearby(), st.lists(st.integers(0, 65535), max_size=60)))
def test_window_matches_the_model(window: int, seqs: list[int]) -> None:
    w = ReplayWindow(window)
    assert [w.check(s) for s in seqs] == model(window, seqs)
    assert w.bitmap < 1 << window


@given(windows, st.integers(0, 65535), st.lists(st.integers(0, 16000), max_size=80))
def test_never_accepts_a_number_twice_within_half_the_space(
    window: int, start: int, offsets: list[int]
) -> None:
    # Guide 7.1: anti-replay never accepts a duplicate. Within less than half
    # the sequence space nothing wraps, so an accepted number stays used.
    w = ReplayWindow(window)
    accepted: set[int] = set()
    for k in offsets:
        seq = (start + k) % 65536
        if w.check(seq) is Verdict.ACCEPT:
            assert seq not in accepted
            accepted.add(seq)
