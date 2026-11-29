# SPDX-License-Identifier: AGPL-3.0-or-later
"""Loopback adapter over Pyrsos-SIM bursts: frames round-trip exactly (T2.3)."""

import asyncio

from pyrsos.adapters.loopback import LoopbackAdapter, LoopbackLink
from pyrsos.adapters.sim import BurstType, DataBurst, RateBurst, decode_burst, encode_burst, profile
from pyrsos.codec import decode_frame
from pyrsos.link_api import (
    AdapterEvent,
    ErrorCategory,
    Health,
    HealthEvent,
    JobEvent,
    JobState,
    JobTracker,
    ProfileRef,
    QueueFull,
    RxFailure,
    RxFrame,
    TxJob,
    submit_job,
)
from tests.golden import ctx_sim, frame, vectors
from tests.manual_clock import ManualClock

S = JobState
LIFECYCLE = [S.ACCEPTED, S.QUEUED, S.PTT_ON, S.TX_STARTED, S.TX_COMPLETED, S.COMPLETED]


def pair() -> tuple[LoopbackLink, LoopbackAdapter, LoopbackAdapter, ManualClock]:
    clock, link = ManualClock(5000), LoopbackLink()
    return link, LoopbackAdapter(clock, link), LoopbackAdapter(clock, link), clock


def job(*frames: bytes, robust: bool = True) -> TxJob:
    return TxJob(frames, robust=robust, pollable_last=True)


async def send(a: LoopbackAdapter, *jobs: TxJob) -> list[int]:
    """Submits ``jobs`` and lets the loop transmit them. Up to max_queue (8)
    jobs are submitted before the loop runs, so they share one transmission pass."""
    ids = []
    for start in range(0, len(jobs), a.capabilities.max_queue):
        ids += [await a.submit(j) for j in jobs[start : start + a.capabilities.max_queue]]
        await asyncio.sleep(0)  # transmission runs on the loop after submit() returns
    return ids


def rx(events: list[AdapterEvent]) -> list[RxFrame]:
    return [e for e in events if isinstance(e, RxFrame)]


def job_states(events: list[AdapterEvent]) -> list[tuple[int, JobState]]:
    return [(e.job_id, e.state) for e in events if isinstance(e, JobEvent)]


def test_every_vector_frame_round_trips_with_exact_boundaries() -> None:
    link, a, b, _ = pair()
    frames = [frame(v) for v in vectors()["frames_valid"]]
    bursts = [tuple(frames[i : i + 2]) for i in range(0, len(frames), 2)]  # robust mode fits two
    asyncio.run(send(a, *(job(*f) for f in bursts)))
    got = rx(b.drain())
    assert [r.data for r in got] == frames
    assert all(r.mode == 0 and r.at_ms == 5000 and r.snr_db is None for r in got)
    for r, v in zip(got, vectors()["frames_valid"], strict=True):
        assert decode_frame(r.data, ctx_sim()).header.type is not None, v["id"]
    assert len(link.bursts) == len(bursts)


def test_eight_frames_in_one_fast_burst() -> None:
    clock, link = ManualClock(0), LoopbackLink()
    a, b = LoopbackAdapter(clock, link, data_mode=2), LoopbackAdapter(clock, link)
    frames = tuple(bytes([n]) * (n * 30 + 1) for n in range(8))  # 1 to 211 bytes
    asyncio.run(send(a, job(*frames, robust=False)))
    assert [r.data for r in rx(b.drain())] == list(frames)
    assert decode_burst(link.bursts[0]) == DataBurst(2, frames)


def test_lifecycle_is_legal_and_sent_after_submit_returns() -> None:
    async def scenario() -> None:
        _, a, _, clock = pair()
        tracker = JobTracker(a.capabilities)
        job_id, violation = await submit_job(a, tracker, job(b"\x01x"), clock.now_ms)
        assert violation is None
        assert a.drain() == []  # nothing before the loop runs the transmission
        await asyncio.sleep(0)
        events = a.drain()
        assert job_states(events) == [(job_id, s) for s in LIFECYCLE]
        assert all(tracker.observe(e) is None for e in events if isinstance(e, JobEvent))
        assert not tracker.is_open(job_id)

    asyncio.run(scenario())


def test_robust_jobs_use_the_robust_mode_and_others_the_data_mode() -> None:
    clock, link = ManualClock(0), LoopbackLink()
    a, b = LoopbackAdapter(clock, link, data_mode=1), LoopbackAdapter(clock, link)
    asyncio.run(send(a, job(b"r"), job(b"d", robust=False)))
    assert [(r.data, r.mode) for r in rx(b.drain())] == [(b"r", 0), (b"d", 1)]


def test_every_other_adapter_hears_and_the_sender_does_not() -> None:
    clock, link = ManualClock(0), LoopbackLink()
    a, b, c = (LoopbackAdapter(clock, link) for _ in range(3))
    asyncio.run(send(b, job(b"\x01hello")))
    assert rx(a.drain())[0].data == rx(c.drain())[0].data == b"\x01hello"
    assert rx(b.drain()) == []


def test_jobs_go_out_in_order_one_burst_each() -> None:
    link, a, b, _ = pair()
    ids = asyncio.run(send(a, job(b"1"), job(b"2"), job(b"3")))
    assert [r.data for r in rx(b.drain())] == [b"1", b"2", b"3"]
    done = [i for i, s in job_states(a.drain()) if s is S.COMPLETED]
    assert done == ids and len(link.bursts) == 3


def test_a_job_the_profile_cannot_carry_fails_with_config() -> None:
    link, a, b, _ = pair()
    too_many = job(*(b"x",) * 9)
    too_big = job(bytes(profile.MTU + 1))
    too_long = job(bytes(256), bytes(94))  # over 10 s in the robust mode
    ids = asyncio.run(send(a, too_many, too_big, too_long))
    events = a.drain()
    for job_id in ids:
        assert [(s) for i, s in job_states(events) if i == job_id] == [S.ACCEPTED, S.FAILED]
    assert all(
        e.error is ErrorCategory.CONFIG
        for e in events
        if isinstance(e, JobEvent) and e.state is S.FAILED
    )
    assert link.bursts == [] and b.drain() == []


def test_queue_limit_and_cancel_before_transmission() -> None:
    async def scenario() -> None:
        clock, link = ManualClock(0), LoopbackLink()
        a = LoopbackAdapter(clock, link, profile.capabilities(max_queue=2))
        b = LoopbackAdapter(clock, link)
        first = await a.submit(job(b"1"))
        second = await a.submit(job(b"2"))
        assert a.queue_depth() == 2
        try:
            await a.submit(job(b"3"))
        except QueueFull:
            pass
        else:  # pragma: no cover - the assertion below reports it
            raise AssertionError("third job accepted beyond max_queue")
        await a.cancel(first)
        await a.cancel(99)  # unknown: nothing
        await asyncio.sleep(0)
        events = a.drain()
        assert (first, S.CANCELLED) in job_states(events)
        cancelled = [e for e in events if isinstance(e, JobEvent) and e.state is S.CANCELLED]
        assert cancelled[0].bytes_on_air is False
        assert [r.data for r in rx(b.drain())] == [b"2"]
        assert a.queue_depth() == 0
        await a.cancel(second)  # already sent: nothing
        assert a.drain() == []

    asyncio.run(scenario())


def test_bad_bursts_become_receive_failures_and_rate_bursts_are_ignored() -> None:
    link, a, b, _ = pair()
    link.send(a, b"\x00\x00\x01\x00\x05abc")
    link.send(a, encode_burst(RateBurst(BurstType.RATE_REQUEST, 1, 2)))
    assert b.drain() == [RxFailure(None, 5000)]


def test_open_and_close() -> None:
    async def scenario() -> list[AdapterEvent]:
        link, a, b, _ = pair()
        got: list[AdapterEvent] = []

        async def consume() -> None:
            async for e in b.events():
                got.append(e)

        task = asyncio.create_task(consume())
        assert await b.open(profile.PROFILE) == b.capabilities
        await b.open(ProfileRef(0x8002, 1))
        await send(a, job(b"\x01x"))
        await asyncio.sleep(0)
        await b.close()
        await asyncio.wait_for(task, 1)
        link.send(a, encode_burst(DataBurst(0, (b"late",))))
        assert b.drain() == []  # a closed adapter hears nothing
        return got

    got = asyncio.run(scenario())
    assert got[:2] == [
        HealthEvent(Health.READY, at_ms=got[0].at_ms),
        HealthEvent(Health.FAILED, ErrorCategory.CONFIG),
    ]
    assert [e.data for e in got if isinstance(e, RxFrame)] == [b"\x01x"]
