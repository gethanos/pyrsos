# SPDX-License-Identifier: AGPL-3.0-or-later
"""Discrete-event runner, station clocks, simulated adapter, capture and replay (T2.5)."""

import asyncio
from functools import partial
from pathlib import Path

import pytest

from pyrsos.adapters.sim import BurstType, RateBurst, encode_burst
from pyrsos.adapters.sim import profile as sim_profile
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
)
from pyrsos.sim import (
    Delivery,
    GilbertElliott,
    PathModel,
    ReplayAdapter,
    Simulation,
    load,
    loads,
    received,
)
from pyrsos.sim.runner import FORGET_AFTER_MS
from tests.golden import frame, vectors
from tests.scenarios_many import Run

S = JobState
FRAMES = [frame(v) for v in vectors()["frames_valid"]]


def job(*frames: bytes, robust: bool = True) -> TxJob:
    return TxJob(frames, robust=robust, pollable_last=True)


def submit(adapter: object, j: TxJob) -> int:
    return asyncio.run(adapter.submit(j))  # type: ignore[attr-defined]


def rx(events: list[AdapterEvent]) -> list[RxFrame]:
    return [e for e in events if isinstance(e, RxFrame)]


def jobs(events: list[AdapterEvent]) -> list[JobEvent]:
    return [e for e in events if isinstance(e, JobEvent)]


# ------------------------------------------------------------------ the queue


def test_actions_run_in_time_order_and_fifo_at_equal_times() -> None:
    sim, log = Simulation(1), []
    for at, name in ((30, "c"), (10, "a"), (10, "b"), (20, "x")):
        sim.schedule(at, lambda n=name: log.append((sim.now_ms, n)))
    assert sim.pending() == 4
    assert sim.run(until_ms=20) == 3 and sim.now_ms == 20
    assert log == [(10, "a"), (10, "b"), (20, "x")]
    assert sim.run() == 1 and log[-1] == (30, "c")
    sim.run(until_ms=500)
    assert sim.now_ms == 500
    with pytest.raises(ValueError, match="before now"):
        sim.schedule(499, lambda: None)


def test_named_random_streams_are_reproducible_and_separate() -> None:
    a, b = Simulation(7), Simulation(7)
    assert [a.rng("backoff").random() for _ in range(5)] == [
        b.rng("backoff").random() for _ in range(5)
    ]
    assert a.rng("backoff").random() != a.rng("halves").random()
    assert Simulation(8).rng("backoff").random() != Simulation(7).rng("backoff").random()


def test_station_clocks_offset_drift_and_utc() -> None:
    sim = Simulation(1)
    plain = sim.add_station("A")
    skewed = sim.add_station("B", offset_ms=1500, drift_ppm=100, utc_base_s=1_800_000_000)
    sim.run(until_ms=60_000)
    assert plain.clock.monotonic_ms() == 60_000 and plain.clock.utc_s() is None
    assert skewed.clock.monotonic_ms() == 1500 + 60_000 + 6  # 100 ppm of 60 s
    assert skewed.clock.utc_s() == 1_800_000_060
    with pytest.raises(ValueError, match="already exists"):
        sim.add_station("A")


# -------------------------------------------------------------- transmission


def test_burst_timing_follows_appendix_a() -> None:
    sim = Simulation(1, PathModel(delay_ms=30))
    a, b = sim.add_station("A"), sim.add_station("B", offset_ms=7)
    tracker = JobTracker(a.capabilities)
    job_id = submit(a, job(FRAMES[0]))
    tracker.submitted(job_id, 0)
    assert a.drain() == []  # nothing before the runner runs (Guide 6.4)
    sim.run()
    events = jobs(a.drain())
    assert [e.state for e in events] == [
        S.ACCEPTED,
        S.QUEUED,
        S.PTT_ON,
        S.TX_STARTED,
        S.TX_COMPLETED,
        S.COMPLETED,
    ]
    assert all(tracker.observe(e) is None for e in events)
    burst_bytes = 3 + 2 + len(FRAMES[0])
    airtime = sim_profile.airtime_ms(burst_bytes, 0)
    times = {e.state: e.at_ms for e in events}
    assert (times[S.PTT_ON], times[S.TX_STARTED], times[S.TX_COMPLETED]) == (0, 50, 50 + airtime)
    (got,) = rx(b.drain())
    assert got.data == FRAMES[0] and got.mode == 0
    assert got.at_ms == 7 + 50 + airtime + 30  # B's clock at the end of arrival


def test_jobs_are_sent_one_at_a_time_with_ptt_off_gap() -> None:
    sim = Simulation(1)
    a, b = sim.add_station("A", data_mode=2), sim.add_station("B")
    for f in FRAMES[:3]:
        submit(a, job(f, robust=False))
    sim.run()
    starts = [e.at_ms for e in jobs(a.drain()) if e.state is S.PTT_ON]
    ends = [r["t"] for r in sim.capture.for_station("B")]
    assert [r.data for r in rx(b.drain())] == FRAMES[:3]
    assert starts[1] == ends[0] + 20 and starts[2] == ends[1] + 20  # A.4 PTT-off latency
    assert {r["mode"] for r in sim.capture.records} == {2}


def test_a_job_the_profile_cannot_carry_fails_and_the_next_goes_out() -> None:
    sim = Simulation(1)
    a, b = sim.add_station("A"), sim.add_station("B")
    bad, good = submit(a, job(bytes(256), bytes(94))), submit(a, job(b"\x01ok"))
    sim.run()
    events = jobs(a.drain())
    assert [e.state for e in events if e.job_id == bad] == [S.ACCEPTED, S.FAILED]
    assert next(e for e in events if e.state is S.FAILED).error is ErrorCategory.CONFIG
    assert [e.state for e in events if e.job_id == good][-1] is S.COMPLETED
    assert [r.data for r in rx(b.drain())] == [b"\x01ok"]


def test_queue_limit_and_cancel() -> None:
    sim = Simulation(1)
    a = sim.add_station("A", max_queue=2)
    sim.add_station("B")
    first, second = submit(a, job(b"1")), submit(a, job(b"2"))
    with pytest.raises(QueueFull):
        submit(a, job(b"3"))
    asyncio.run(a.cancel(second))
    asyncio.run(a.cancel(99))
    sim.run()
    events = jobs(a.drain())
    cancelled = [e for e in events if e.state is S.CANCELLED]
    assert [(e.job_id, e.bytes_on_air) for e in cancelled] == [(second, False)]
    assert [e.state for e in events if e.job_id == first][-1] is S.COMPLETED
    asyncio.run(a.cancel(first))  # already sent: nothing
    assert a.drain() == [] and a.queue_depth() == 0


def test_an_arrival_missed_while_transmitting_is_lost_not_delayed() -> None:
    sim = Simulation(1)
    a, b = sim.add_station("A"), sim.add_station("B")
    submit(a, job(FRAMES[0]))
    submit(b, job(FRAMES[1]))  # both key at once: each is deaf to the other
    sim.run()
    assert rx(a.drain()) == [] and rx(b.drain()) == []
    assert sorted(r["dir"] for r in sim.capture.records) == ["deaf", "deaf", "tx", "tx"]
    sim.run(until_ms=600_000)  # nothing turns up later
    assert rx(a.drain()) == [] and rx(b.drain()) == []


def test_a_collision_is_sensed_recorded_and_not_decoded() -> None:
    # A and C cannot hear each other and key at once; B hears both, equally
    # strong, so neither survives (decision 0097).
    sim = Simulation(1)
    a, b, c = sim.add_station("A"), sim.add_station("B"), sim.add_station("C")
    sim.channel.set_link("A", "C", PathModel(audible=False))
    submit(a, job(FRAMES[0]))
    submit(c, job(FRAMES[1]))
    sim.run()
    events = b.drain()
    assert rx(events) == []
    failures = [e for e in events if isinstance(e, RxFailure)]
    assert len(failures) == 2 and all(f.mode is None for f in failures)  # one per burst
    busy = [e.health for e in events if isinstance(e, HealthEvent)]
    assert busy == [Health.BUSY, Health.READY]  # sensed while it arrived
    collided = [r for r in sim.capture.records if r["dir"] == "collided"]
    assert sorted((r["from"], r["with"], r["frame"]) for r in collided) == [
        ("A", ["C"], FRAMES[0].hex().upper()),
        ("C", ["A"], FRAMES[1].hex().upper()),
    ]
    assert received(sim.capture, "B") == []  # a replay gives B nothing


F2 = 7_150_000


def test_a_retuned_station_hears_only_its_new_frequency() -> None:
    # Decision 0099: B moves to F2 and settles; A, still on the discovery
    # frequency, no longer reaches it, and nothing at all is reported for that.
    sim = Simulation(1)
    a, b = sim.add_station("A"), sim.add_station("B", settle_ms=300)
    sim.schedule(1_000, lambda: b.retune(F2))
    sim.run(until_ms=1_000)
    b.drain()
    submit(a, job(FRAMES[0]))
    sim.run(until_ms=60_000)
    assert b.drain() == [HealthEvent(Health.READY, at_ms=1_300)]  # settled, then silence
    assert not any(r["dir"] in ("deaf", "collided") for r in sim.capture.for_station("B"))
    sim.schedule(sim.now_ms, lambda: a.retune(F2))
    sim.run(until_ms=sim.now_ms + 500)
    submit(a, job(FRAMES[1]))
    sim.run()
    assert [r.data for r in rx(b.drain())] == [FRAMES[1]]


def test_retuning_is_recorded_and_settles_exactly_on_time() -> None:
    sim = Simulation(1)
    a = sim.add_station("A", drift_ppm=100, settle_ms=250)
    sim.add_station("B")
    sim.schedule(10_000, lambda: a.retune(F2))
    sim.run(until_ms=10_000)
    (tune,) = [r for r in sim.capture.records if r["dir"] == "tune"]
    assert tune == {
        "t": 10_000,
        "station": "A",
        "clock": 10_001,  # A's clock, 100 ppm fast
        "dir": "tune",
        "dial": F2,
        "settle_ms": 250,
    }
    assert sim.channel.dial_at("A", 10_249) is None and sim.channel.dial_at("A", 10_250) == F2
    assert loads(sim.capture.dumps()).records == sim.capture.records  # a valid version 2 capture
    assert received(sim.capture, "A") == []


def test_the_busy_detector_senses_only_its_own_frequency() -> None:
    sim = Simulation(1)
    a, b, c = sim.add_station("A"), sim.add_station("B"), sim.add_station("C")
    sim.schedule(0, lambda: c.retune(F2))
    sim.run(until_ms=1_000)
    b.drain()
    submit(c, job(FRAMES[0]))  # on F2: B, on the discovery frequency, senses nothing
    sim.run(until_ms=30_000)
    assert [e for e in b.drain() if isinstance(e, HealthEvent)] == []
    submit(a, job(FRAMES[1]))
    sim.run()
    busy = [e.health for e in b.drain() if isinstance(e, HealthEvent)]
    assert busy == [Health.BUSY, Health.READY]


def test_a_retune_clears_what_the_busy_detector_counted() -> None:
    sim = Simulation(1)
    a, b = sim.add_station("A"), sim.add_station("B", settle_ms=100)
    submit(a, job(bytes(200)))  # a long burst
    sim.run(until_ms=60)  # A keys at 50 ms, so B senses it
    assert b.assessment().health is Health.BUSY
    b.retune(F2)
    assert b.assessment().health is Health.READY
    sim.run()
    health = [e.health for e in b.drain() if isinstance(e, HealthEvent)]
    assert health == [Health.BUSY, Health.READY]  # the second: settled on F2
    assert rx(b.drain()) == []


def test_undecodable_and_rate_bursts() -> None:
    sim = Simulation(1)
    sim.add_station("A")
    b = sim.add_station("B")
    sim.schedule(5, lambda: b._arrive(Delivery("A", "B", b"\x00\x00\x00", 0, 5, 0)))
    rate = encode_burst(RateBurst(BurstType.RATE_REQUEST, 1, 1))
    sim.schedule(6, lambda: b._arrive(Delivery("A", "B", rate, 0, 6, 0)))
    sim.run()
    assert b.drain() == [RxFailure(None, 5)]


def test_open_close_and_events() -> None:
    sim = Simulation(1)
    a, b = sim.add_station("A"), sim.add_station("B")

    async def scenario() -> list[AdapterEvent]:
        got: list[AdapterEvent] = []

        async def consume() -> None:
            async for e in b.events():
                got.append(e)

        task = asyncio.create_task(consume())
        await b.open(sim_profile.PROFILE)
        await b.open(ProfileRef(0x8002, 1))
        await a.submit(job(b"\x01x"))
        sim.run()
        await asyncio.sleep(0)
        await b.close()
        await asyncio.wait_for(task, 1)
        return got

    got = asyncio.run(scenario())
    assert got[:2] == [
        HealthEvent(Health.READY, at_ms=got[0].at_ms),
        HealthEvent(Health.FAILED, ErrorCategory.CONFIG),
    ]
    assert [e.data for e in rx(got)] == [b"\x01x"]
    submit(a, job(b"\x01late"))
    sim.run()
    assert b.drain() == []  # a closed station hears nothing


# ----------------------------------------------------------------- captures


def scenario(seed: int) -> Simulation:
    """Three stations, a lossy, fading, jittery channel with duplicates."""
    model = PathModel(
        loss=0.1,
        fading=GilbertElliott(8_000, 2_000),
        delay_ms=20,
        jitter_ms=200,
        duplicate=0.1,
        duplicate_ms=500,
        reorder=0.1,
        reorder_ms=3_000,
    )
    sim = Simulation(seed, model)
    stations = [
        sim.add_station(n, offset_ms=i * 333, drift_ppm=i * 50) for i, n in enumerate("ABC")
    ]
    for i, f in enumerate(FRAMES * 3):
        sim.schedule(i * 4_000, partial(submit, stations[i % 3], job(f)))
    sim.run()
    return sim


def test_same_seed_gives_an_identical_capture() -> None:
    one = scenario(11).capture.dumps()
    assert scenario(11).capture.dumps() == one
    assert scenario(12).capture.dumps() != one
    kinds = {r["dir"] for r in loads(one).records}
    assert kinds >= {"tx", "rx"}


def test_capture_round_trips_through_a_file(tmp_path: Path) -> None:
    sim = scenario(3)
    path = tmp_path / "run.pyrcap"
    sim.capture.write(path)
    loaded = load(path)
    assert loaded.header == {"seed": 3, "profile": "8001/1"}
    assert loaded.dumps() == sim.capture.dumps()
    first = path.read_text(encoding="utf-8").splitlines()[0]
    assert first == '{"profile":"8001/1","pyrcap":2,"seed":3}'


def test_a_version_1_capture_still_reads_and_keeps_its_version() -> None:
    text = '{"pyrcap":1,"seed":3}\n{"dir":"deaf","station":"B"}\n'
    old = loads(text)
    assert old.version == 1 and old.dumps() == text
    with pytest.raises(ValueError):  # collided records came with version 2
        loads('{"pyrcap":1}\n{"dir":"collided","station":"B"}\n')
    new = loads('{"pyrcap":2}\n{"dir":"collided","station":"B","with":["C"]}\n')
    assert new.version == 2 and new.records[0]["with"] == ["C"]


def test_bad_captures_are_refused() -> None:
    for text in (
        "",
        '{"pyrcap":3}\n',
        '{"pyrcap":1}\n{"dir":"sideways","station":"A"}\n',
        '{"pyrcap":1}\n{"dir":"rx"}\n',
    ):
        with pytest.raises(ValueError):
            loads(text)


def test_replay_gives_a_station_exactly_what_it_heard() -> None:
    sim = scenario(5)
    heard = rx(sim.stations["B"].drain())
    capture = loads(sim.capture.dumps())
    assert received(capture, "B") == [RxFrame(f.data, f.mode, f.at_ms, None) for f in heard]
    replay = ReplayAdapter(capture, "B")
    assert asyncio.run(replay.open(sim_profile.PROFILE)) == replay.capabilities

    async def play() -> list[AdapterEvent]:
        return [e async for e in replay.events()]

    events = asyncio.run(play())
    assert events[0] == HealthEvent(Health.READY, at_ms=events[0].at_ms)
    assert rx(events) == received(capture, "B")
    assert replay.step() is None


def test_replay_reports_submitted_jobs_when_told() -> None:
    replay = ReplayAdapter(scenario(5).capture, "A")
    tracker = JobTracker(replay.capabilities)
    job_id = submit(replay, job(b"\x01x"))
    tracker.submitted(job_id, 0)
    assert replay.queue_depth() == 0 and replay.sent == [job(b"\x01x")]
    first = replay.step()
    assert first is not None
    replay.complete_sent()
    replay.complete_sent()  # nothing left to report
    events = jobs(replay.drain())
    assert [e.state for e in events][-1] is S.COMPLETED and len(events) == 6
    assert all(e.at_ms == first.at_ms and tracker.observe(e) is None for e in events)
    asyncio.run(replay.cancel(job_id))
    asyncio.run(replay.close())
    assert replay.step() is None


def test_forgetting_bounds_the_channel_and_changes_no_reception() -> None:
    """Decision 0105: the runner lets the channel forget what ended over
    FORGET_AFTER_MS ago. That horizon is longer than the longest burst, and two
    hours of a busy channel come out the same with forgetting on and off, while
    the channel keeps only the last minutes."""
    longest = sim_profile.airtime_ms(8 * (3 + 2 + sim_profile.MTU), sim_profile.ROBUST_MODE)
    assert longest < FORGET_AFTER_MS

    def capture(forgetting: bool) -> tuple[list[dict[str, object]], int]:
        run = Run(3, qsy=True)
        run.w.sim.forgetting = forgetting
        run.w.run(2 * 60 * 60_000)
        kept = sum(len(spans) for spans in run.w.sim.channel._tx.values())
        return run.w.sim.capture.records, kept

    with_forgetting, kept = capture(True)
    without, kept_all = capture(False)
    assert with_forgetting == without
    assert kept < kept_all and kept <= 12 * 200  # about two minutes of bursts at most
