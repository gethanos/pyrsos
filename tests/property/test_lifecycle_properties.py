# SPDX-License-Identifier: AGPL-3.0-or-later
"""Job lifecycle tracker against a plain model of spec 3.5 item 3 (T2.1)."""

from hypothesis import given
from hypothesis import strategies as st

from pyrsos.link_api import (
    AdapterCapabilities,
    JobEvent,
    JobState,
    JobTracker,
    ProfileRef,
    TimingDecl,
)

RANK = [  # spec 3.5 item 3, in order; the three terminals share the last rank
    [JobState.ACCEPTED],
    [JobState.QUEUED],
    [JobState.PTT_ON],
    [JobState.TX_STARTED],
    [JobState.TX_COMPLETED],
    [JobState.LINK_ACKED],
    [JobState.COMPLETED, JobState.FAILED, JobState.CANCELLED],
]


def rank(state: JobState) -> int:
    return next(i for i, group in enumerate(RANK) if state in group)


def model(states: list[JobState], arq: bool) -> list[bool]:
    """Which events a correct tracker accepts: strictly rising rank, nothing
    after the first terminal, link_acked only with link ARQ."""
    out, last, ended = [], -1, False
    for s in states:
        ok = not ended and rank(s) > last and (s is not JobState.LINK_ACKED or arq)
        out.append(ok)
        if ok:
            last, ended = rank(s), rank(s) == len(RANK) - 1
    return out


@given(st.lists(st.sampled_from(list(JobState)), max_size=12), st.booleans())
def test_tracker_matches_the_model(states: list[JobState], arq: bool) -> None:
    caps = AdapterCapabilities(
        1,
        (ProfileRef(0x8001, 1),),
        256,
        128,
        (0,),
        0,
        "native" if arq else "none",
        False,
        4,
        TimingDecl("a", "b", 1, 1, False),
    )
    t = JobTracker(caps)
    t.submitted(1, 0)
    got = []
    for i, s in enumerate(states):
        on_air = True if s is JobState.CANCELLED else None
        got.append(t.observe(JobEvent(1, s, i, bytes_on_air=on_air)) is None)
    assert got == model(states, arq)
    assert len(t) == (0 if any(g and rank(s) == 6 for g, s in zip(got, states, strict=True)) else 1)
