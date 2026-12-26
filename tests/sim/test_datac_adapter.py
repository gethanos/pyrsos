# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Pyrsos-DATAC adapter over the audio channel (T7.4): the adapter contract of
spec 3.5 and 3.6, and link conformance K01 to K03 on a real modem."""

import asyncio
import random

import pytest

pytest.importorskip("numpy")

import numpy as np

from pyrsos.adapters.datac import profile
from pyrsos.adapters.datac.adapter import DatacAdapter
from pyrsos.adapters.datac.block import FORMAT, room
from pyrsos.adapters.datac.busy import BusyDetector
from pyrsos.adapters.datac.codec2 import Codec2, Codec2Error
from pyrsos.codec import decode_envelope
from pyrsos.gateway.txcontrol import DutyCycle, SimRadio, TxController, TxPolicy, TxRequest, run_now
from pyrsos.link_api import (
    AdapterEvent,
    ErrorCategory,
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
from pyrsos.sim import Simulation
from pyrsos.sim.audio import AudioChannel, AudioPath, Multipath
from pyrsos.sim.audiobench import PIECE_MS, AudioBench
from pyrsos.sim.clock import StationClock
from pyrsos.transport.antireplay import ReplayWindow, Verdict
from tests.codec2 import needs_codec2
from tests.golden import by_id, ctx_sim, frame

pytestmark = needs_codec2

S = JobState
SENT = [S.ACCEPTED, S.QUEUED, S.TX_STARTED, S.TX_COMPLETED, S.COMPLETED]
RECORD = frame(by_id("V-RECORD-SINGLE-IM-001"))
BEACON = frame(by_id("V-BEACON-001"))
LONGEST = bytes([7]) * profile.MTU  # which only the robust mode itself carries
POOR = Multipath(delay_ms=2.0, spread_hz=0.7071)


class Station:
    """An adapter on the bench, its events, and a check of its job lifecycles."""

    def __init__(self, bench: AudioBench, name: str, offset_ms: int, data_mode: int) -> None:
        self.sim = bench.sim
        self.clock = StationClock(self.sim, offset_ms)
        self.device = bench.device(name, self.clock)
        self.adapter = DatacAdapter(
            self.clock,
            self.device,
            lambda call: self.sim.schedule(self.sim.now_ms, call),
            data_mode=data_mode,
        )
        self.device.listener = self.adapter
        self.log: list[AdapterEvent] = []
        self.tracker = JobTracker(self.adapter.capabilities)
        self.adapter.listener = self._event
        run_now(self.adapter.open(profile.PROFILE))

    def _event(self, event: AdapterEvent) -> None:
        if isinstance(event, JobEvent):
            assert self.tracker.observe(event) is None
        self.log.append(event)

    def submit(self, *frames: bytes, robust: bool = True) -> int:
        return self.submit_job(TxJob(frames, robust=robust, pollable_last=False))

    def submit_job(self, job: TxJob) -> int:
        job_id, violation = run_now(
            submit_job(self.adapter, self.tracker, job, self.clock.monotonic_ms())
        )
        assert violation is None
        return job_id

    def jobs(self, job_id: int) -> list[JobEvent]:
        return [e for e in self.log if isinstance(e, JobEvent) and e.job_id == job_id]

    def frames(self) -> list[RxFrame]:
        return [e for e in self.log if isinstance(e, RxFrame)]

    def channel(self) -> list[HealthEvent]:
        return [e for e in self.log if isinstance(e, HealthEvent)]


def two(
    snr_db: float = 15.0,
    multipath: Multipath | None = None,
    seed: int = 1,
    offset_ms: int = 0,
    data_mode: int = 0,
) -> tuple[Simulation, Station, Station]:
    sim, channel = Simulation(seed), AudioChannel(seed)
    for pair in (("A", "B"), ("B", "A")):
        channel.set_path(*pair, AudioPath(snr_db, multipath))
    bench = AudioBench(sim, channel)
    a, b = Station(bench, "A", 0, data_mode), Station(bench, "B", offset_ms, data_mode)
    sim.run(until_ms=2_000)
    return sim, a, b


# --------------------------------------------------------------- the contract


def test_frames_arrive_exactly_and_the_job_reports_its_life() -> None:
    sim, a, b = two(offset_ms=7_000_000)
    job = a.submit(RECORD, BEACON)
    assert a.jobs(job) == []  # nothing before submit() returned
    sim.run(until_ms=8_000)
    assert [(f.data, f.mode) for f in b.frames()] == [(RECORD, 0), (BEACON, 0)]
    events = a.jobs(job)
    assert [e.state for e in events] == SENT  # no PTT event: the adapter does not see it
    started, completed = events[2].at_ms, events[3].at_ms
    assert started - 2_000 == 20 + profile.PTT_ON_MS  # the device's latency, then silence
    assert abs(completed - started - profile.MODES[0].burst_ms) <= 10
    # RX completion, on the receiver's own clock, soon after TX completion.
    assert 0 < b.frames()[0].at_ms - 7_000_000 - completed <= 100
    assert a.frames() == []  # never its own burst
    assert len(a.tracker) == 0


def test_a_faster_burst_carries_four_of_the_longest_frames() -> None:
    sim, a, b = two(data_mode=1)
    full = [bytes([i]) * profile.MTU for i in range(1, 5)]
    a.submit(*full, robust=False)
    a.submit(LONGEST, robust=True)  # control stays in the robust mode
    sim.run(until_ms=14_000)
    assert [(f.data, f.mode) for f in b.frames()] == [*((f, 1) for f in full), (LONGEST, 0)]


@pytest.mark.parametrize(
    ("sizes", "mode"),
    [((28,), 5), ((29,), 4), ((52,), 4), ((53,), 0), ((10, 17), 5), ((10, 18), 4), ((124,), 0)],
)
def test_a_robust_burst_goes_in_the_shortest_mode_that_holds_it(
    sizes: tuple[int, ...], mode: int
) -> None:
    # Decision 0136. The airtime and the band that are asked for are that mode's.
    sim, a, b = two()
    sent = [random.Random(n).randbytes(size) for n, size in enumerate(sizes)]
    job = TxJob(tuple(sent), robust=True, pollable_last=False)
    assert a.adapter.airtime_ms(job) == 50 + profile.MODES[mode].burst_ms
    assert a.adapter.audio_hz(job) == profile.MODES[mode].audio_hz
    job_id = a.submit(*sent)
    sim.run(until_ms=8_000)
    assert [(f.data, f.mode) for f in b.frames()] == [(data, mode) for data in sent]
    started, completed = (e.at_ms for e in a.jobs(job_id)[2:4])
    assert abs(completed - started - profile.MODES[mode].burst_ms) <= 10
    # No other mode's receiver took the burst for one of its own.
    assert not [e for e in b.log if isinstance(e, RxFailure)]


def test_a_job_no_block_can_carry_fails_and_the_next_one_goes_out() -> None:
    sim, a, b = two()
    too_long, too_many = a.submit(bytes(125)), a.submit(bytes(124), RECORD)
    good = a.submit(RECORD)
    sim.run(until_ms=8_000)
    for job in (too_long, too_many):
        assert [e.state for e in a.jobs(job)] == [S.ACCEPTED, S.FAILED]
        assert a.jobs(job)[-1].error is ErrorCategory.CONFIG
    assert [e.state for e in a.jobs(good)] == SENT and len(b.frames()) == 1


def test_a_full_queue_refuses() -> None:
    _, a, _ = two()
    for _ in range(a.adapter.capabilities.max_queue):
        a.submit(RECORD)
    with pytest.raises(QueueFull):
        run_now(a.adapter.submit(TxJob((RECORD,), True, False)))
    assert a.adapter.queue_depth() == a.adapter.capabilities.max_queue


def test_cancel_before_and_during_the_burst() -> None:
    sim, a, b = two()
    first, waiting = a.submit(RECORD), a.submit(RECORD)
    sim.run(until_ms=3_500)
    run_now(a.adapter.cancel(waiting))
    run_now(a.adapter.cancel(first))
    run_now(a.adapter.cancel(99))  # an unknown job is no matter
    last = a.submit(BEACON)  # at once, while the receiver still waits for the cut one's end
    sim.run(until_ms=12_000)
    assert [e.state for e in a.jobs(waiting)] == [S.CANCELLED]
    assert a.jobs(waiting)[0].bytes_on_air is False
    assert [e.state for e in a.jobs(first)] == [S.ACCEPTED, S.QUEUED, S.TX_STARTED, S.CANCELLED]
    assert a.jobs(first)[-1].bytes_on_air is True
    assert [e.state for e in a.jobs(last)] == SENT
    assert [f.data for f in b.frames()] == [BEACON]  # the cut burst is not a frame


def test_cancel_in_the_silence_before_the_burst_puts_nothing_on_air() -> None:
    sim, a, b = two()
    job = a.submit(RECORD)
    sim.run(until_ms=2_030)
    run_now(a.adapter.cancel(job))
    sim.run(until_ms=8_000)
    assert a.jobs(job)[-1].state is S.CANCELLED and a.jobs(job)[-1].bytes_on_air is False
    assert [e.health for e in b.channel()] == [Health.READY]  # b heard nothing


def test_the_channel_is_busy_during_a_burst_and_every_change_is_reported() -> None:
    sim, a, b = two(offset_ms=5_000)
    ready = b.channel()
    assert [e.health for e in ready] == [Health.READY]
    job = a.submit(RECORD)
    sim.run(until_ms=8_000)
    started, completed = (e.at_ms + 5_000 for e in a.jobs(job)[2:4])
    _, busy, clear = b.channel()
    assert busy.health is Health.BUSY and clear.health is Health.READY
    assert busy.at_ms is not None and clear.at_ms is not None
    assert 0 < busy.at_ms - started <= 150
    assert 0 < clear.at_ms - completed <= 800
    # The sender's own burst is busy to itself, and clear only once it has listened.
    own_busy, own_clear = a.channel()[1:]
    assert (own_busy.health, own_clear.health) == (Health.BUSY, Health.READY)
    assert own_clear.at_ms is not None and 150 <= own_clear.at_ms - completed + 5_000 <= 400


def test_a_station_that_was_sending_hears_the_answer() -> None:
    sim, a, b = two()
    a.submit(RECORD)
    sim.run(until_ms=5_900)  # a's burst ends at about 5.5 s
    b.submit(BEACON)
    sim.run(until_ms=12_000)
    assert [f.data for f in a.frames()] == [BEACON]


def test_a_burst_sent_while_the_receiver_sends_is_lost_and_later_ones_are_not() -> None:
    sim, a, b = two()
    a.submit(RECORD)
    sim.run(until_ms=3_000)
    b.submit(RECORD)  # both on the air
    sim.run(until_ms=9_000)
    assert a.frames() == b.frames() == []
    a.submit(BEACON)
    sim.run(until_ms=15_000)
    assert [f.data for f in b.frames()] == [BEACON]


def test_a_burst_that_does_not_decode_is_a_failure_with_its_mode() -> None:
    sim, a, b = two(snr_db=-4.5)
    for _ in range(4):
        a.submit(LONGEST)
    sim.run(until_ms=20_000)
    failures = [e for e in b.log if isinstance(e, RxFailure)]
    assert failures and all(f.mode == 0 for f in failures)
    metrics = [e for e in b.log if isinstance(e, Metrics)]
    assert metrics[-1].decode_fail == len(failures)
    assert metrics[-1].decode_ok == len(b.frames())


def test_a_block_that_breaks_the_profile_is_a_failure() -> None:
    sim, a, b = two()
    burst = a.adapter._modulators[0].modulate(bytes([FORMAT ^ 1]) + bytes(125))
    a.device.play(burst, 0, lambda at: None, lambda at: None)
    sim.run(until_ms=8_000)
    assert [type(e) for e in b.log if isinstance(e, RxFrame | RxFailure)] == [RxFailure]


def test_metrics_follow_each_burst() -> None:
    sim, a, b = two(snr_db=6.0)
    a.submit(LONGEST)
    sim.run(until_ms=8_000)
    (m,) = [e for e in b.log if isinstance(e, Metrics)]
    (f,) = b.frames()
    assert (m.at_ms, m.decode_ok, m.decode_fail, m.mode) == (f.at_ms, 1, 0, 0)
    assert m.bandwidth_hz == 800 and m.quality is None
    assert m.goodput_bps == pytest.approx(len(LONGEST) * 8 / 60)
    # The modem's estimate for 6 dB is 3.6 in 3 kHz, so 4.4 in 2500 Hz (decision 0113).
    assert m.snr_db == f.snr_db == pytest.approx(4.4, abs=0.8) and not m.measured
    sim.run(until_ms=70_000)
    a.submit(BEACON)
    sim.run(until_ms=76_000)
    last = [e for e in b.log if isinstance(e, Metrics)][-1]
    assert last.goodput_bps == pytest.approx(len(BEACON) * 8 / 60)  # the first is over a minute old


def test_a_lost_device_fails_every_job_until_the_adapter_is_opened_again() -> None:
    sim, a, b = two()
    on_air, waiting = a.submit(RECORD), a.submit(RECORD)
    sim.run(until_ms=3_000)
    a.adapter.device_lost()
    a.adapter.device_lost()  # said twice, it is lost once
    assert a.jobs(on_air)[-1].state is a.jobs(waiting)[-1].state is S.FAILED
    assert a.jobs(waiting)[-1].error is ErrorCategory.DEVICE
    assert a.channel()[-1] == HealthEvent(Health.FAILED, ErrorCategory.DEVICE)
    with pytest.raises(RuntimeError):
        run_now(a.adapter.submit(TxJob((RECORD,), True, False)))
    before = len(a.log)
    sim.run(until_ms=9_000)
    assert len(a.log) == before  # a closed modem says nothing
    run_now(a.adapter.open(profile.PROFILE))
    sim.run(until_ms=11_000)
    assert a.channel()[-1].health is Health.READY  # after a new assessment
    count = len(b.frames())
    a.submit(BEACON)
    sim.run(until_ms=17_000)
    assert [f.data for f in b.frames()[count:]] == [BEACON]


def test_a_burst_that_broke_off_fails_alone_and_the_modem_goes_on() -> None:
    sim, a, b = two()
    a.adapter.burst_failed()  # nothing is playing: nothing happens
    job = a.submit(RECORD)
    sim.run(until_ms=3_000)
    a.device.stop()  # what a sound card does when its sound runs dry
    a.adapter.burst_failed()
    assert a.jobs(job)[-1].state is S.FAILED and a.jobs(job)[-1].error is ErrorCategory.DEVICE
    sim.run(until_ms=9_000)
    job = a.submit(BEACON)
    sim.run(until_ms=15_000)
    assert [e.state for e in a.jobs(job)] == SENT and b.frames()[-1].data == BEACON


def test_missed_sound_keeps_the_time_and_is_not_taken_for_a_quiet_channel() -> None:
    sim, a, b = two()
    sim.run(until_ms=10_000)
    b.device.listener = None  # nothing reaches the modem for ten seconds
    sim.run(until_ms=20_000)
    b.adapter.missed(80_000, b.clock.monotonic_ms())
    b.device.listener = b.adapter
    before = len(b.channel())
    sim.run(until_ms=30_000)
    assert len(b.channel()) == before  # silence as the noise floor would mean busy for ever
    job = a.submit(RECORD)
    sim.run(until_ms=36_000)
    completed = a.jobs(job)[3].at_ms
    assert 0 < b.frames()[-1].at_ms - completed <= 100


def test_open_refuses_another_profile_and_a_missing_library() -> None:
    sim, a, _ = two()
    before = len(a.log)
    run_now(a.adapter.open(ProfileRef(0x8001, 1)))
    assert a.log[before:] == [HealthEvent(Health.FAILED, ErrorCategory.CONFIG)]

    def missing() -> Codec2:
        raise Codec2Error("not installed")

    broken = DatacAdapter(a.clock, a.device, lambda call: None, library=missing)
    broken.listener = a._event
    run_now(broken.open(profile.PROFILE))
    assert a.log[before + 1 :] == [HealthEvent(Health.FAILED, ErrorCategory.MODEM)]


def test_events_can_be_read_as_a_stream_that_ends_with_close() -> None:
    sim, a, _ = two()
    a.adapter.listener = None

    async def read() -> list[AdapterEvent]:
        found: list[AdapterEvent] = []

        async def reader() -> None:
            async for event in a.adapter.events():
                found.append(event)

        task = asyncio.create_task(reader())
        await asyncio.sleep(0)
        on_air = await a.adapter.submit(TxJob((RECORD,), True, False))
        waiting = await a.adapter.submit(TxJob((RECORD,), True, False))
        sim.run(until_ms=3_000)
        await a.adapter.close()
        await task
        ends = {e.job_id: e for e in found if isinstance(e, JobEvent) and e.state is S.CANCELLED}
        assert ends[on_air].bytes_on_air is True and ends[waiting].bytes_on_air is False
        return found

    assert HealthEvent(Health.BUSY, at_ms=2_000) in asyncio.run(read())


# ------------------------------------------------------------ what it declares


@pytest.mark.parametrize("multipath", [None, POOR], ids=["steady", "fading"])
@pytest.mark.parametrize("mode", profile.MODES)
def test_received_frames_are_reported_within_the_declared_bound(
    mode: int, multipath: Multipath | None
) -> None:
    data = RECORD[: min(len(RECORD), room(mode) - 1)]
    decl = two()[1].adapter.capabilities.timing
    assert decl.measured and decl.meets(2_000)
    late = []
    for seed in range(2):
        sim, a, b = two(10.0, multipath, seed, data_mode=mode)
        for i in range(3):
            sim.run(until_ms=2_000 + 9_000 * i + random.Random(seed * 10 + i).randrange(PIECE_MS))
            job, before = a.submit(data, robust=False), len(b.frames())
            sim.run(until_ms=sim.now_ms + 8_000)
            for f in b.frames()[before:]:  # none, if it faded
                late.append(f.at_ms - a.jobs(job)[3].at_ms)
    assert len(late) >= 4
    assert min(late) >= -decl.tx_uncertainty_ms
    assert max(late) <= decl.rx_uncertainty_ms + decl.tx_uncertainty_ms


def sound(level: np.ndarray, seed: int = 7) -> np.ndarray:
    """Noise of 35 steps rms, its level in dB given for each tenth of a second."""
    noise = np.random.default_rng(seed).normal(0, 35, 800 * len(level))
    return noise * np.repeat(10 ** (level / 20), 800)


def busy_for(detector: BusyDetector, samples: np.ndarray) -> int:
    """Tenths of a second after which the detector said busy."""
    count = 0
    for piece in samples.reshape(-1, 800):
        detector.hear(piece.astype(np.int16).tobytes())
        count += detector.busy is True
    return count


def test_noise_that_rises_and_falls_is_not_busy() -> None:
    # As the noise of a band does, and a radio's automatic gain.
    time_s = np.arange(3_000) / 10
    detector = BusyDetector()
    assert busy_for(detector, sound(3 * np.sin(2 * np.pi * time_s / 40))) == 0
    assert detector.busy is False


def test_noise_after_a_silent_radio_is_not_busy() -> None:
    # A radio that gives no sound for some seconds, as in another mode or after transmitting.
    level = np.zeros(1_800)
    level[600:660] = -60
    assert busy_for(BusyDetector(), sound(level)) == 0


@pytest.mark.parametrize(("above_db", "sensed"), [(3, False), (6, False), (15, True), (25, True)])
def test_only_a_strong_signal_is_busy(above_db: int, sensed: bool) -> None:
    detector = BusyDetector()
    assert busy_for(detector, sound(np.zeros(600))) == 0
    during = busy_for(detector, sound(np.full(100, float(above_db)), seed=8))
    assert during >= 98 if sensed else during == 0
    busy_for(detector, sound(np.zeros(20)))
    assert detector.busy is False


def test_a_weak_burst_of_the_modem_is_still_noticed() -> None:
    sim, a, b = two(snr_db=0.0)
    sim.run(until_ms=6_000)
    job = a.submit(RECORD)
    sim.run(until_ms=13_000)
    started = a.jobs(job)[2].at_ms
    busy = next(e for e in b.channel() if e.health is Health.BUSY)
    assert busy.at_ms is not None and 0 < busy.at_ms - started <= 600


def test_noise_alone_is_never_busy() -> None:
    channel, detector = AudioChannel(4), BusyDetector()
    for second in range(300):
        detector.hear(channel.listen("A", second * 8_000, 8_000))
        assert detector.busy is not True
    assert detector.busy is False


def test_digital_silence_is_clear() -> None:
    detector = BusyDetector()
    detector.hear(bytes(2 * 8_000 * 3))
    assert detector.busy is False


# --------------------------------------------------------- K01 to K03 (spec 14.4)


class Keyed:
    """A station whose jobs go out only under a grant of the transmit controller."""

    def __init__(self, station: Station) -> None:
        self.station = station
        policy = TxPolicy(frozenset({1}), {1: ((7_000_000, 7_200_000),)}, DutyCycle(10_000, 0.5))
        self.radio = SimRadio()
        self.controller = TxController(station.clock, station.sim, self.radio, policy)
        for event in station.channel():
            self.controller.adapter_ready()
            self.controller.channel_assessed(event.health is Health.BUSY, event.at_ms)

    async def send(self, *frames: bytes) -> list[JobEvent]:
        request = TxRequest(1, 7_100_000, profile.MODES[0].audio_hz, est_airtime_ms=5_000)
        async with await self.controller.request(request):
            job = self.station.submit(*frames)
            while self.station.tracker.is_open(job):
                self.station.sim.run(until_ms=self.station.sim.now_ms + PIECE_MS)
        return self.station.jobs(job)


def settle(keyed: Keyed) -> None:
    station = keyed.station
    station.sim.run(until_ms=station.sim.now_ms + 1_000)
    last = station.channel()[-1]
    keyed.controller.adapter_ready()
    keyed.controller.channel_assessed(last.health is Health.BUSY, last.at_ms)


def test_K01_the_same_frame_sent_twice_is_processed_once() -> None:
    _, a, b = two()
    keyed = Keyed(a)
    for _ in range(2):  # the bytes of a repeated burst are the same, its sequence too
        run_now(keyed.send(RECORD))
        settle(keyed)
    window = ReplayWindow(64)
    verdicts = [
        window.check(decode_envelope(f.data, ctx_sim()).header.sequence) for f in b.frames()
    ]
    assert [f.data for f in b.frames()] == [RECORD, RECORD]
    assert verdicts.count(Verdict.DUPLICATE) == 1
    assert keyed.radio.keyed_count == 2 and not keyed.radio.keyed


def test_K02_a_job_that_fails_reports_no_transmission_and_goes_out_again() -> None:
    sim, a, b = two()
    keyed = Keyed(a)
    sim.schedule(sim.now_ms + 1_000, a.adapter.device_lost)
    failed = run_now(keyed.send(RECORD))
    assert failed[-1].state is S.FAILED and S.TX_COMPLETED not in {e.state for e in failed}
    assert not keyed.radio.keyed
    run_now(a.adapter.open(profile.PROFILE))
    sim.run(until_ms=sim.now_ms + 4_000)
    settle(keyed)
    sent = run_now(keyed.send(RECORD))
    settle(keyed)
    assert [e.state for e in sent] == SENT
    assert b.frames()[-1].data == RECORD


def test_K03_without_link_arq_a_job_ends_once_and_is_never_link_acknowledged() -> None:
    _, a, _ = two(snr_db=-30.0)  # nobody hears it
    assert a.adapter.capabilities.link_arq == "none"
    keyed = Keyed(a)
    events = run_now(keyed.send(RECORD))
    assert [e.state for e in events] == SENT  # sent once, and never repeated by the modem
    settle(keyed)
    assert keyed.radio.keyed_count == 1
    late = JobEvent(events[0].job_id, S.TX_COMPLETED, a.clock.monotonic_ms())
    assert a.tracker.observe(late) is not None
