# SPDX-License-Identifier: AGPL-3.0-or-later
"""The narrow modes of Pyrsos-DATAC on the real modem (T7.15; decision 0137): frames of
every size, stations of which only one keeps to them, and a session that moves to a
narrow channel. The station tests run on them with PYRSOS_STATIONS=narrow."""

import random

import pytest

pytest.importorskip("numpy")

import numpy as np

from pyrsos.adapters.datac import profile
from pyrsos.adapters.datac.busy import BusyDetector
from pyrsos.adapters.datac.codec2 import SAMPLE_RATE
from pyrsos.link_api import RxFrame, TxJob
from pyrsos.sim import PathModel, Simulation
from pyrsos.sim.audio import Multipath
from pyrsos.state import Phase
from pyrsos.state.records import RecordDone
from pyrsos.transport.runtime import Answer
from tests.codec2 import needs_codec2
from tests.sim.test_datac_adapter import RECORD, Station, two
from tests.sim.test_runtime_in_simulation import IM, A, B, cfg
from tests.sim_runtime import RuntimeStation, run_now, runtime_station, the_modem

pytestmark = needs_codec2
NARROW = frozenset(profile.NARROW_BURSTS)


def narrow_pair(
    snr_db: float = 10.0, multipath: Multipath | None = None, seed: int = 1
) -> tuple[Simulation, Station, Station]:
    """A keeps to a narrow signal, B does not."""
    sim, a, b = two(snr_db, multipath, seed)
    a.adapter.permit(NARROW)
    return sim, a, b


@pytest.mark.parametrize(
    ("sizes", "mode", "bursts"),
    [
        ((28,), 3, 1),
        ((29,), 2, 1),
        ((52,), 2, 1),
        ((10, 17), 3, 1),
        ((30, 21), 2, 1),
        ((53,), 2, 2),
        ((103,), 2, 2),
        ((104,), 2, 3),
        ((124,), 2, 3),
    ],
)
def test_a_station_on_the_normal_channel_hears_every_narrow_frame(
    sizes: tuple[int, ...], mode: int, bursts: int
) -> None:
    sim, a, b = narrow_pair()
    sent = [random.Random(n).randbytes(size) for n, size in enumerate(sizes)]
    job = TxJob(tuple(sent), robust=False, pollable_last=False)
    burst_ms = profile.MODES[mode].burst_ms
    assert a.adapter.fits(job)
    assert a.adapter.airtime_ms(job) == 50 + bursts * burst_ms
    assert a.adapter.audio_hz(job) == profile.MODES[mode].audio_hz
    job_id = a.submit_job(job)
    sim.run(until_ms=sim.now_ms + bursts * burst_ms + 2_000)
    assert [(f.data, f.mode) for f in b.frames()] == [(data, mode) for data in sent]
    started, completed = (e.at_ms for e in a.jobs(job_id)[2:4])
    assert abs(completed - started - bursts * burst_ms) <= 10 * bursts


def test_only_what_one_block_holds_shares_a_transmission() -> None:
    _, a, _ = narrow_pair()

    def fits(*sizes: int) -> bool:
        return a.adapter.fits(TxJob(tuple(map(bytes, sizes)), robust=False, pollable_last=False))

    assert fits(26, 25) and fits(124)
    assert not fits(26, 26) and not fits(60, 10) and not fits(125)


def test_the_declaration_follows_the_channel() -> None:
    _, a, _ = narrow_pair()
    narrow = a.adapter.capabilities
    assert (narrow.robust_burst_ms, narrow.fragment_max) == (5_440, 103)
    a.adapter.permit(frozenset(profile.MODES))
    normal = a.adapter.capabilities
    assert (normal.robust_burst_ms, normal.fragment_max) == (3_460, None)
    assert narrow.mtu == normal.mtu == 124  # which sessions agree on, whatever the channel


def test_a_frame_with_a_lost_part_is_lost_and_the_next_one_is_not() -> None:
    sim, a, b = narrow_pair()
    lost, whole = random.Random(1).randbytes(124), random.Random(2).randbytes(124)
    received = b.adapter._burst
    bursts = iter([True, False, True, True, True, True])

    def lose_one(mode, burst, at_ms):  # type: ignore[no-untyped-def]
        if mode != 2 or next(bursts):
            received(mode, burst, at_ms)

    b.adapter._burst = lose_one  # type: ignore[method-assign]
    a.submit(lost)
    a.submit(whole)
    sim.run(until_ms=40_000)
    assert [f.data for f in b.frames()] == [whole]


def test_cancel_ends_every_part_of_a_frame() -> None:
    sim, a, b = narrow_pair()
    job = a.submit(bytes(range(124)))
    sim.run(until_ms=sim.now_ms + 8_000)  # in the second of three bursts
    run_now(a.adapter.cancel(job))
    sim.run(until_ms=sim.now_ms + 12_000)
    assert b.frames() == [] and not b.adapter._detector.busy
    assert a.jobs(job)[-1].bytes_on_air


@pytest.mark.parametrize(
    ("hz", "narrow", "busy"),
    [(1_475, True, True), (1_475, False, True), (2_000, False, True), (2_000, True, False)],
)
def test_on_a_narrow_channel_a_signal_beside_it_is_not_in_the_way(
    hz: int, narrow: bool, busy: bool
) -> None:
    detector = BusyDetector(narrow)
    at = np.arange(12 * SAMPLE_RATE)
    noise = np.random.default_rng(3).normal(0, 35, len(at))
    tone = np.where(at > 8 * SAMPLE_RATE, 100 * np.sin(2 * np.pi * hz * at / SAMPLE_RATE), 0.0)
    said = set()
    for piece in np.split(noise + tone, 240):
        detector.hear(piece.astype(np.int16).tobytes())
        said.add(detector.busy)
    assert (True in said) == busy


# -------------------------------------------------------------- whole stations


def stations(
    a_narrow: bool, b_narrow: bool
) -> tuple[Simulation, RuntimeStation, RuntimeStation, int]:
    sim = Simulation(5, PathModel(loss=0.0, snr_db=10.0))
    made = []
    for name, narrow in ((A, a_narrow), (B, b_narrow)):
        with the_modem(narrow=narrow):
            made.append(runtime_station(sim, cfg(name)))
    a, b = made
    for station in made:
        station.runtime.start()
        station.runtime.register_application(IM.app, lambda record: Answer(True))
    sim.run(until_ms=130_000)
    key = a.runtime.connect(B, (IM.app,))
    while a.runtime.sessions[key].state.phase is not Phase.CONNECTED:
        assert sim.now_ms < 300_000
        sim.run(until_ms=sim.now_ms + 1_000)
    return sim, a, b, key


def modes_of(sim: Simulation, name: str) -> set[int]:
    return {r["mode"] for r in sim.capture.records if r["station"] == name and r["dir"] == "tx"}


def deliver(sim: Simulation, a: RuntimeStation, b: RuntimeStation, key: int, size: int) -> None:
    data, before = random.Random(size).randbytes(size), len(a.runtime.record_results)
    assert a.runtime.send_record(key, 1, data) is not None
    limit = sim.now_ms + 900_000
    while len(a.runtime.record_results) == before:
        assert sim.now_ms < limit
        sim.run(until_ms=sim.now_ms + 1_000)
    done = a.runtime.record_results[-1][-1]
    assert isinstance(done, RecordDone) and done.outcome.value == "accepted"
    assert b.runtime.received_records[-1][-1].data == data


@pytest.mark.timeout(600)
@pytest.mark.parametrize(("a_narrow", "b_narrow"), [(True, False), (False, True), (True, True)])
def test_a_session_between_stations_with_either_signal(a_narrow: bool, b_narrow: bool) -> None:
    sim, a, b, key = stations(a_narrow, b_narrow)
    deliver(sim, a, b, key, 30)
    deliver(sim, a, b, key, 300)
    for name, narrow in ((A, a_narrow), (B, b_narrow)):
        modes = modes_of(sim, name)
        assert modes <= NARROW if narrow else not modes & NARROW
    parts = [
        len(bytes.fromhex(r["frame"]))
        for r in sim.capture.records
        if r["station"] == A and r["dir"] == "tx"
    ]
    # A record's fragments are cut to two parts where the sender's signal is narrow.
    assert max(parts) == (profile.NARROW_FRAGMENT if a_narrow else profile.MTU)
    assert a.port.violations == b.port.violations == []


@pytest.mark.timeout(600)
def test_a_session_that_moves_to_a_narrow_channel_goes_on() -> None:
    # K04's change of the occupied bandwidth: what is permitted changes in the middle of a
    # record whose fragments were cut for the normal channel. They go in three parts.
    sim, a, b, key = stations(False, False)
    a.runtime.send_record(key, 1, data := random.Random(9).randbytes(900))
    sim.run(until_ms=sim.now_ms + 9_000)
    assert not b.runtime.received_records
    for station in (a, b):
        station.port.narrow_only = True  # type: ignore[attr-defined]
        station.port._permit()  # type: ignore[attr-defined]
    since = sim.now_ms
    while not a.runtime.record_results:
        assert sim.now_ms < since + 900_000
        sim.run(until_ms=sim.now_ms + 1_000)
    assert b.runtime.received_records[-1][-1].data == data
    later = [r for r in sim.capture.records if r["dir"] == "tx" and r["t"] > since + 5_000]
    assert {r["mode"] for r in later} <= NARROW
    assert any(len(r["frame"]) == 2 * profile.MTU for r in later)
    assert a.port.violations == b.port.violations == []


def test_narrow_bursts_are_reported_with_their_width() -> None:
    sim, a, b = narrow_pair()
    a.submit(RECORD)
    sim.run(until_ms=sim.now_ms + 8_000)
    (frame,) = [e for e in b.log if isinstance(e, RxFrame)]
    assert profile.MODES[frame.mode].bandwidth_hz == 350
    assert a.adapter._modulators[2].burst_samples // (SAMPLE_RATE // 1_000) == 5_390
