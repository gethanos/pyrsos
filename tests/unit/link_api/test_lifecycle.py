# SPDX-License-Identifier: AGPL-3.0-or-later
"""Transmit-job lifecycle and backpressure: spec 3.5 items 3-5, 11.3 (T2.1)."""

import asyncio
import itertools
from collections.abc import AsyncIterator

import pytest

from pyrsos.link_api import (
    AdapterCapabilities,
    AdapterEvent,
    ErrorCategory,
    Fault,
    JobEvent,
    JobState,
    JobTracker,
    ProfileRef,
    QueueFull,
    TimingDecl,
    TxJob,
    Violation,
    submit_job,
)
from pyrsos.link_api.lifecycle import ORDER, TERMINAL

S = JobState
NON_TERMINAL = [S.ACCEPTED, S.QUEUED, S.PTT_ON, S.TX_STARTED, S.TX_COMPLETED, S.LINK_ACKED]
TIMING = TimingDecl("waveform_end", "frame_decoded", 10, 10, False)


def caps(link_arq: str = "none", max_queue: int = 4) -> AdapterCapabilities:
    return AdapterCapabilities(
        1, (ProfileRef(0x8001, 1),), 256, 128, (0, 1, 2), 0, link_arq, False, max_queue, TIMING
    )


def ev(state: JobState, at_ms: int = 0, job_id: int = 7, **kw: object) -> JobEvent:
    if state is S.CANCELLED and "bytes_on_air" not in kw:
        kw["bytes_on_air"] = False
    return JobEvent(job_id, state, at_ms, **kw)


def tracker(link_arq: str = "none", job_id: int = 7) -> JobTracker:
    t = JobTracker(caps(link_arq))
    assert t.submitted(job_id, 0) is None
    return t


def fault(t: JobTracker, event: JobEvent) -> Fault | None:
    v = t.observe(event)
    return None if v is None else v.fault


# -------------------------------------------------------------- legal order


@pytest.mark.parametrize("link_arq", ["none", "native", "profile"])
def test_every_ordered_subset_with_one_terminal_is_legal(link_arq: str) -> None:
    # spec 3.5 item 3: events in order, any unobservable ones omitted, then
    # exactly one terminal event. Checked for every subset and terminal.
    states = [s for s in NON_TERMINAL if s is not S.LINK_ACKED or link_arq != "none"]
    count = 0
    for n in range(len(states) + 1):
        for subset in itertools.combinations(states, n):
            for terminal in (S.COMPLETED, S.FAILED, S.CANCELLED):
                t = tracker(link_arq)
                sent_all = S.TX_COMPLETED in subset or S.LINK_ACKED in subset
                extra = {"bytes_on_air": sent_all} if terminal is S.CANCELLED else {}
                for i, state in enumerate((*subset, terminal)):
                    kw = extra if state is terminal else {}
                    assert t.observe(ev(state, at_ms=i, **kw)) is None, (subset, terminal)
                assert not t.is_open(7) and len(t) == 0
                count += 1
    assert count == 2 ** len(states) * 3


def test_illegal_orders_are_rejected_and_change_nothing() -> None:
    # Every pair where the second event is not later than the first.
    for a, b in itertools.product(NON_TERMINAL, [*NON_TERMINAL, *TERMINAL]):
        if ORDER[b] > ORDER[a]:
            continue
        t = tracker("native")
        assert t.observe(ev(a, 1)) is None
        assert fault(t, ev(b, 2)) is Fault.OUT_OF_ORDER, (a, b)
        assert t.state(7) is a and t.is_open(7)


def test_repeated_event_is_out_of_order() -> None:
    t = tracker()
    assert t.observe(ev(S.QUEUED)) is None
    assert fault(t, ev(S.QUEUED)) is Fault.OUT_OF_ORDER


def test_nothing_after_a_terminal_event() -> None:
    for terminal in TERMINAL:
        t = tracker()
        assert t.observe(ev(terminal)) is None
        for later in [*NON_TERMINAL, *TERMINAL]:
            v = t.observe(ev(later, 5))
            assert v is not None and v.fault is Fault.UNKNOWN_JOB and v.job_id == 7


def test_events_for_jobs_never_submitted() -> None:
    t = JobTracker(caps())
    v = t.observe(ev(S.ACCEPTED, job_id=99))
    assert v == Violation(99, Fault.UNKNOWN_JOB, "accepted")


def test_job_ids_are_unique_while_open_and_reusable_after() -> None:
    t = tracker()
    assert t.submitted(7, 1) == Violation(7, Fault.DUPLICATE_JOB_ID)
    assert t.observe(ev(S.COMPLETED)) is None
    assert t.submitted(7, 2) is None  # spec 3.5 needs unique IDs among live jobs only
    assert t.state(7) is None and t.is_open(7)


def test_link_acked_needs_link_arq() -> None:
    # spec 3.5 item 3 and 11.3: link_acked only where the modem or the profile does ARQ.
    assert fault(tracker("none"), ev(S.LINK_ACKED)) is Fault.LINK_ACK_WITHOUT_ARQ
    assert fault(tracker("native"), ev(S.LINK_ACKED)) is None
    assert fault(tracker("profile"), ev(S.LINK_ACKED)) is None


def test_timestamps_never_go_back() -> None:
    t = tracker()
    t.submitted(8, 100)
    assert fault(t, ev(S.ACCEPTED, 99, job_id=8)) is Fault.TIME_WENT_BACK
    assert t.observe(ev(S.ACCEPTED, 100, job_id=8)) is None
    assert t.observe(ev(S.QUEUED, 100, job_id=8)) is None  # equal is fine
    assert fault(t, ev(S.PTT_ON, 50, job_id=8)) is Fault.TIME_WENT_BACK


def test_error_category_only_on_failed() -> None:
    assert fault(tracker(), ev(S.FAILED, error=ErrorCategory.MODEM)) is None
    assert fault(tracker(), ev(S.FAILED)) is None  # a job failure may lack a category
    for state in [*NON_TERMINAL[:5], S.COMPLETED, S.CANCELLED]:
        got = fault(tracker(), ev(state, error=ErrorCategory.TIMEOUT))
        assert got is Fault.ERROR_NOT_ON_FAILED, state


def test_cancellation_reports_bytes_on_air() -> None:
    # spec 3.5 item 5: cancelling an on-air job reports whether bytes went out.
    assert fault(tracker(), JobEvent(7, S.CANCELLED, 0)) is Fault.BYTES_ON_AIR_MISSING
    for state in [*NON_TERMINAL[:5], S.COMPLETED, S.FAILED]:
        got = fault(tracker(), ev(state, bytes_on_air=True))
        assert got is Fault.BYTES_ON_AIR_NOT_ON_CANCELLED, state
    # Queued or keyed: either answer is possible.
    for before in (S.QUEUED, S.PTT_ON, S.TX_STARTED):
        for on_air in (False, True):
            t = tracker()
            t.observe(ev(before))
            assert fault(t, ev(S.CANCELLED, 1, bytes_on_air=on_air)) is None
    # After tx_completed every byte was on air: "none sent" contradicts it.
    for before, arq in ((S.TX_COMPLETED, "none"), (S.LINK_ACKED, "native")):
        t = tracker(arq)
        t.observe(ev(before))
        assert fault(t, ev(S.CANCELLED, 1, bytes_on_air=False)) is Fault.CANCEL_CONTRADICTS_TX
        assert fault(t, ev(S.CANCELLED, 1, bytes_on_air=True)) is None


def test_acceptance_is_not_transmission() -> None:
    # spec 3.5 item 3: command acceptance is never evidence of transmission.
    t = tracker()
    assert not t.transmitted(7)
    for state in (S.ACCEPTED, S.QUEUED, S.PTT_ON):
        t.observe(ev(state))
        assert not t.transmitted(7)
    t.observe(ev(S.TX_STARTED))
    assert t.transmitted(7)
    t2 = tracker()
    t2.observe(ev(S.TX_COMPLETED))  # tx_started omitted
    assert t2.transmitted(7)
    assert not t.transmitted(99)


def test_queries_follow_the_job() -> None:
    t = tracker()
    assert (t.state(7), t.is_open(7), len(t)) == (None, True, 1)
    t.observe(ev(S.QUEUED))
    assert t.state(7) is S.QUEUED
    t.observe(ev(S.FAILED, 3, error=ErrorCategory.DEVICE))
    assert (t.state(7), t.is_open(7), len(t)) == (None, False, 0)


# ------------------------------------------------------------- backpressure


def test_room_and_depth_against_max_queue() -> None:
    t = JobTracker(caps(max_queue=2))
    assert t.has_room(0) and t.has_room(1) and not t.has_room(2)
    assert t.check_depth(2) is None
    assert t.check_depth(3) == Violation(None, Fault.QUEUE_OVERFLOW, "depth 3 > max_queue 2")


class _Adapter:
    """Just enough of ModemAdapter for submit_job."""

    def __init__(self, depth: int, ids: list[int], refuse: bool = False) -> None:
        self.depth, self.ids, self.refuse, self.calls = depth, ids, refuse, 0

    async def open(self, profile: ProfileRef) -> AdapterCapabilities:
        return caps()

    async def close(self) -> None:
        return None

    async def submit(self, job: TxJob) -> int:
        self.calls += 1
        if self.refuse:
            raise QueueFull
        self.depth += 1
        return self.ids.pop(0)

    async def cancel(self, job_id: int) -> None:
        return None

    def fits(self, job: TxJob) -> bool:
        return True

    def queue_depth(self) -> int:
        return self.depth

    async def _events(self) -> AsyncIterator[AdapterEvent]:
        for e in ():
            yield e

    def events(self) -> AsyncIterator[AdapterEvent]:
        return self._events()


JOB = TxJob((b"frame",), robust=True, pollable_last=True)


def test_submit_registers_the_returned_id() -> None:
    a, t = _Adapter(0, [11, 12]), JobTracker(caps(max_queue=2))
    assert asyncio.run(submit_job(a, t, JOB, 5)) == (11, None)
    assert t.is_open(11) and t.observe(ev(S.ACCEPTED, 5, job_id=11)) is None
    assert asyncio.run(submit_job(a, t, JOB, 6)) == (12, None)


def test_full_queue_refuses_without_calling_the_adapter() -> None:
    a, t = _Adapter(2, [11]), JobTracker(caps(max_queue=2))
    with pytest.raises(QueueFull):
        asyncio.run(submit_job(a, t, JOB, 0))
    assert a.calls == 0 and len(t) == 0


def test_adapter_refusal_reaches_the_caller() -> None:
    a, t = _Adapter(0, [11], refuse=True), JobTracker(caps(max_queue=2))
    with pytest.raises(QueueFull):
        asyncio.run(submit_job(a, t, JOB, 0))
    assert a.calls == 1 and len(t) == 0


def test_submit_reports_a_reused_id_and_an_overfull_adapter() -> None:
    a, t = _Adapter(0, [11, 11]), JobTracker(caps(max_queue=4))
    asyncio.run(submit_job(a, t, JOB, 0))
    assert asyncio.run(submit_job(a, t, JOB, 1)) == (11, Violation(11, Fault.DUPLICATE_JOB_ID))
    b, u = _Overfilling(0, [21]), JobTracker(caps(max_queue=1))
    job_id, v = asyncio.run(submit_job(b, u, JOB, 0))
    assert job_id == 21 and v is not None and v.fault is Fault.QUEUE_OVERFLOW


class _Overfilling(_Adapter):
    """Takes a job and then claims two queued jobs, above its max_queue of 1."""

    async def submit(self, job: TxJob) -> int:
        self.depth = 2
        return self.ids.pop(0)


# ------------------------------------------------------- decision 0078


def test_impossible_capabilities_are_refused() -> None:
    # Finding 36: a declaration that cannot be true is refused before anything
    # relies on it; valid boundary values pass.
    import dataclasses

    import pytest

    good = caps()
    assert dataclasses.replace(good, mtu=64, discovery_max=64, max_queue=1).mtu == 64
    for change in (
        {"mtu": 63},
        {"discovery_max": 10},
        {"robust_mode": 99},
        {"modes": ()},
        {"link_arq": "sometimes"},
        {"max_queue": 0},
        {"profiles": ()},
        {"api_version": 0},
        {"frames_per_burst": 0},
        {"ack_initial_ms": 2_999},
        {"robust_burst_ms": 0},
        {"fragment_max": 63},
        {"fragment_max": good.mtu + 1},
        {"timing": dataclasses.replace(good.timing, rx_uncertainty_ms=-1)},
    ):
        with pytest.raises(ValueError, match="adapter capabilities"):
            dataclasses.replace(good, **change)  # type: ignore[arg-type]


def test_a_channel_assessment_carries_its_time() -> None:
    # Finding 29: BUSY and READY without a time cannot be told from late ones.
    import pytest

    from pyrsos.link_api import Health, HealthEvent

    with pytest.raises(ValueError):
        HealthEvent(Health.READY)
    assert HealthEvent(Health.BUSY, at_ms=5).at_ms == 5
    assert HealthEvent(Health.FAILED).at_ms is None  # no assessment, no time


def test_impossible_metrics_are_refused() -> None:
    # Decision 0083: refused where the adapter makes the report, not where a
    # station uses it; valid boundary values pass.
    import pytest

    from pyrsos.link_api import Metrics

    assert Metrics(0, quality="very_poor", frame_error_rate=1.0, bandwidth_hz=1).quality
    for bad in (
        {"quality": "excellent"},
        {"frame_error_rate": 1.5},
        {"frame_error_rate": -0.1},
        {"decode_ok": -1},
        {"link_retransmissions": -2},
        {"bandwidth_hz": 0},
        {"goodput_bps": -5.0},
        {"snr_db": float("nan")},
        {"snr_db": float("inf")},
        {"goodput_bps": float("inf")},
        {"frame_error_rate": float("nan")},
    ):
        with pytest.raises(ValueError, match="adapter metrics"):
            Metrics(0, **bad)  # type: ignore[arg-type]


def test_the_contract_and_the_scheduler_know_the_same_quality_classes() -> None:
    from pyrsos.link_api.interface import QUALITIES
    from pyrsos.transport.scheduler import Quality

    assert {q.value for q in Quality} == QUALITIES


def test_timing_meets_half_the_relative_bound_each_way() -> None:
    """Spec 3.6, decision 0101 point 2: TX and RX each at most half the bound, so
    two adapters that both meet it stay within the bound together."""
    assert TimingDecl("burst_end", "burst_decoded", 1_000, 1_000, True).meets(2_000)
    assert not TimingDecl("burst_end", "burst_decoded", 1_001, 10, True).meets(2_000)
    assert not TimingDecl("burst_end", "burst_decoded", 10, 1_001, True).meets(2_000)
    assert TimingDecl("burst_end", "burst_decoded", 10, 10, False).meets(2_000)
