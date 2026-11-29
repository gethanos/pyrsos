# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fake adapter with scripted events (T2.2)."""

import asyncio

import pytest

from pyrsos.adapters.fake import (
    SENT,
    SENT_LINK_ACKED,
    TX_FAILS,
    FakeAdapter,
    pyrsos_sim_capabilities,
)
from pyrsos.link_api import (
    AdapterEvent,
    ErrorCategory,
    Fault,
    Health,
    HealthEvent,
    JobEvent,
    JobState,
    JobTracker,
    Metrics,
    ProfileRef,
    QueueFull,
    RxFailure,
    RxFrame,
    TxJob,
    submit_job,
)
from tests.manual_clock import ManualClock

S = JobState
JOB = TxJob((b"\x01frame",), robust=True, pollable_last=True)
SIM = ProfileRef(0x8001, 1)


def fake(
    link_arq: str = "none", max_queue: int = 8, **kw: object
) -> tuple[FakeAdapter, ManualClock]:
    clock = ManualClock(1000)
    return FakeAdapter(clock, pyrsos_sim_capabilities(link_arq, max_queue), **kw), clock


def submit(a: FakeAdapter, job: TxJob = JOB) -> int:
    return asyncio.run(a.submit(job))


def states(events: list[AdapterEvent]) -> list[JobState]:
    return [e.state for e in events if isinstance(e, JobEvent)]


# ---------------------------------------------------------------- lifecycle


@pytest.mark.parametrize(
    ("link_arq", "script"),
    [("none", SENT), ("native", SENT_LINK_ACKED), ("profile", SENT_LINK_ACKED)],
)
def test_default_script_is_a_legal_lifecycle(link_arq: str, script: tuple[JobState, ...]) -> None:
    a, clock = fake(link_arq)
    tracker = JobTracker(a.capabilities)
    job_id = submit(a)
    assert tracker.submitted(job_id, clock.now_ms) is None
    assert a.drain() == []  # nothing before submit() returned, nothing until stepped
    seen = []
    while a.step():
        clock.advance(10)
        (event,) = a.drain()
        assert isinstance(event, JobEvent) and event.job_id == job_id
        assert tracker.observe(event) is None
        seen.append(event.state)
    assert tuple(seen) == script
    assert not tracker.is_open(job_id) and a.jobs[job_id].done


def test_events_are_stamped_with_the_injected_clock() -> None:
    a, clock = fake()
    submit(a)
    a.step()
    clock.advance(250)
    a.step()
    times = [e.at_ms for e in a.drain() if isinstance(e, JobEvent)]
    assert times == [1000, 1250]


def test_step_one_job_or_all_and_finish() -> None:
    a, _ = fake()
    j1, j2 = submit(a), submit(a)
    assert a.step(j2) == 1
    assert [(e.job_id, e.state) for e in a.drain() if isinstance(e, JobEvent)] == [(j2, S.ACCEPTED)]
    assert a.step() == 2  # every open job, in submission order
    assert [(e.job_id, e.state) for e in a.drain() if isinstance(e, JobEvent)] == [
        (j1, S.ACCEPTED),
        (j2, S.QUEUED),
    ]
    assert a.finish(j1) == len(SENT) - 1
    assert a.finish() == len(SENT) - 2
    assert a.finish() == 0 and a.step() == 0


def test_tx_failure_script_for_k02() -> None:
    # spec 14.4 K02: the adapter accepts the job, TX fails, no TX completion.
    a, _ = fake(script=lambda _id, _job: TX_FAILS)
    tracker = JobTracker(a.capabilities)
    job_id = submit(a)
    tracker.submitted(job_id, 0)
    a.finish()
    events = [e for e in a.drain() if isinstance(e, JobEvent)]
    assert [e.state for e in events] == list(TX_FAILS)
    assert events[-1].error is ErrorCategory.MODEM
    for e in events[:-1]:
        assert tracker.observe(e) is None
        assert not tracker.transmitted(job_id)
    assert tracker.observe(events[-1]) is None


def test_per_job_scripts() -> None:
    a, _ = fake(script=lambda job_id, job: TX_FAILS if job.robust else SENT)
    ok = submit(a, TxJob((b"x",), robust=False, pollable_last=False))
    bad = submit(a)
    a.finish()
    done = {e.job_id: e.state for e in a.drain() if isinstance(e, JobEvent)}
    assert done == {ok: S.COMPLETED, bad: S.FAILED}


def test_an_illegal_script_is_emitted_as_written_for_the_tracker_to_catch() -> None:
    a, _ = fake(script=lambda _id, _job: (S.QUEUED, S.ACCEPTED, S.COMPLETED))
    tracker = JobTracker(a.capabilities)
    tracker.submitted(submit(a), 0)
    a.finish()
    verdicts = [tracker.observe(e) for e in a.drain() if isinstance(e, JobEvent)]
    assert verdicts[0] is None
    assert verdicts[1] is not None and verdicts[1].fault is Fault.OUT_OF_ORDER


# ------------------------------------------------------- queue and cancel


def test_queue_depth_counts_jobs_not_yet_on_air() -> None:
    a, _ = fake(max_queue=2)
    j1, _j2 = submit(a), submit(a)
    assert a.queue_depth() == 2
    with pytest.raises(QueueFull):
        submit(a)
    assert len(a.jobs) == 2  # the refused job is not recorded
    for _ in range(3):  # accepted, queued, ptt_on
        a.step(j1)
    assert a.queue_depth() == 2
    a.step(j1)  # tx_started
    assert a.queue_depth() == 1
    assert submit(a) == 3
    a.finish()
    assert a.queue_depth() == 0


def test_submit_job_refuses_at_the_fakes_max_queue() -> None:
    a, _ = fake(max_queue=1)
    tracker = JobTracker(a.capabilities)
    assert asyncio.run(submit_job(a, tracker, JOB, 0)) == (1, None)
    with pytest.raises(QueueFull):
        asyncio.run(submit_job(a, tracker, JOB, 0))


def test_cancel_reports_whether_bytes_went_out() -> None:
    a, _ = fake()
    queued, on_air = submit(a), submit(a)
    a.step(queued)
    for _ in range(4):
        a.step(on_air)  # up to tx_started
    asyncio.run(a.cancel(queued))
    asyncio.run(a.cancel(on_air))
    cancelled = {
        e.job_id: e.bytes_on_air
        for e in a.drain()
        if isinstance(e, JobEvent) and e.state is S.CANCELLED
    }
    assert cancelled == {queued: False, on_air: True}
    assert a.step() == 0  # cancelled jobs emit nothing more


def test_cancel_of_a_finished_or_unknown_job_does_nothing() -> None:
    a, _ = fake()
    job_id = submit(a)
    a.finish()
    a.drain()
    asyncio.run(a.cancel(job_id))
    asyncio.run(a.cancel(99))
    assert a.drain() == []


def test_a_scripted_cancel_carries_bytes_on_air() -> None:
    a, _ = fake(script=lambda _id, _job: (S.ACCEPTED, S.TX_STARTED, S.CANCELLED))
    tracker = JobTracker(a.capabilities)
    tracker.submitted(submit(a), 0)
    a.finish()
    events = [e for e in a.drain() if isinstance(e, JobEvent)]
    assert events[-1].bytes_on_air is True
    assert all(tracker.observe(e) is None for e in events)


# -------------------------------------------------------- other injections


def test_open_reports_health() -> None:
    a, _ = fake()
    assert asyncio.run(a.open(SIM)) == a.capabilities and a.opened == SIM
    (ready,) = a.drain()
    assert ready == HealthEvent(Health.READY, at_ms=ready.at_ms) and ready.at_ms is not None
    asyncio.run(a.open(ProfileRef(0x8002, 1)))
    assert a.drain() == [HealthEvent(Health.FAILED, ErrorCategory.CONFIG)]


def test_receive_health_and_metrics_injection() -> None:
    a, clock = fake()
    a.receive(b"\x01\x20frame", mode=1, snr_db=7.5)
    clock.advance(5)
    a.receive_failure()
    a.health(Health.DEGRADED, ErrorCategory.DEVICE)
    a.metrics(snr_db=4.0, decode_ok=3, mode=1, quality="fair")
    assert a.drain() == [
        RxFrame(b"\x01\x20frame", 1, 1000, 7.5),
        RxFailure(0, 1005),
        HealthEvent(Health.DEGRADED, ErrorCategory.DEVICE),
        Metrics(1005, 4.0, 3, 0, 1, None, "fair", True),
    ]


def test_events_iterator_delivers_in_order_and_ends_on_close() -> None:
    async def scenario() -> list[AdapterEvent]:
        a, _ = fake()
        got: list[AdapterEvent] = []

        async def consume() -> None:
            async for event in a.events():
                got.append(event)

        task = asyncio.create_task(consume())
        await a.open(SIM)
        job_id = await a.submit(JOB)
        await asyncio.sleep(0)
        a.finish(job_id)
        a.receive(b"\x01x")
        await asyncio.sleep(0)
        await a.close()
        await asyncio.wait_for(task, 1)
        return got

    got = asyncio.run(scenario())
    assert got[0] == HealthEvent(Health.READY, at_ms=got[0].at_ms)
    assert states(got) == list(SENT)
    assert isinstance(got[-1], RxFrame)
