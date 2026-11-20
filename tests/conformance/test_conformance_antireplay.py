# SPDX-License-Identifier: AGPL-3.0-or-later
"""Anti-replay conformance: spec 4.4 and 14.4 A01 to A04 (T1.7).

A05 needs session lookup (T3.6) and A06 the start-up silence (M3); both build
on the window tested here.
"""

import pytest

from pyrsos.transport.antireplay import ReplayWindow, Verdict

A, D, S = Verdict.ACCEPT, Verdict.DUPLICATE, Verdict.STALE
WINDOW = 64  # Pyrsos-SIM (spec A.1)


def run(seqs: list[int]) -> list[Verdict]:
    w = ReplayWindow(WINDOW)
    return [w.check(s) for s in seqs]


@pytest.mark.conformance("A01")
def test_A01_sequence_wrap_accepted_in_order() -> None:
    assert run([65533, 65534, 65535, 0, 1, 2]) == [A] * 6
    # The wrap is not a special case: the same holds from any start.
    for start in (0, 32767, 65500):
        assert run([(start + k) % 65536 for k in range(200)]) == [A] * 200


@pytest.mark.conformance("A02")
def test_A02_gap_never_blocks_later_frames() -> None:
    # Frame 10 is lost forever: 11 to 13 are accepted as they arrive, nothing
    # waits for 10 (spec 4.4: no delivery order).
    assert run([8, 9, 11, 12, 13]) == [A] * 5
    # Should 10 turn up late after all, it is still new, and accepted once.
    assert run([8, 9, 11, 12, 13, 10, 10]) == [A] * 6 + [D]


@pytest.mark.conformance("A03")
def test_A03_duplicate_inside_window_not_reprocessed() -> None:
    # A DUPLICATE verdict means the payload is not processed again; only the
    # duplicate response of 9.3 is sent, by the session machine (T3).
    assert run([100, 100]) == [A, D]
    assert run([100, 101, 102, 100]) == [A, A, A, D]
    assert run([100, 100 + WINDOW - 1, 100]) == [A, A, D]
    assert run([65535, 0, 65535]) == [A, A, D]


@pytest.mark.conformance("A04")
def test_A04_frame_older_than_window_discarded() -> None:
    assert run([1000, 1000 - WINDOW]) == [A, S]
    assert run([1000, 1001, 1000 - WINDOW]) == [A, A, S]
    assert run([10, 10 + WINDOW, 10]) == [A, A, S]  # accepted once, now too old
    assert run([5, 5 + 32768]) == [A, S]  # half the space ahead is not newer
