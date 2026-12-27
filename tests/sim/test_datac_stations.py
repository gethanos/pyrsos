# SPDX-License-Identifier: AGPL-3.0-or-later
"""Rate control on the real modem, between whole stations (T7.5; decision 0116)."""

from collections.abc import Callable

import pytest

pytest.importorskip("numpy")

from pyrsos.adapters.datac import profile
from pyrsos.adapters.datac.block import RateCode, RateItem
from pyrsos.adapters.datac.codec2 import Received
from pyrsos.adapters.datac.rate import UNANSWERED
from pyrsos.link_api import LinkFrame, TxJob
from pyrsos.sim import Simulation
from pyrsos.sim.audio import MODERATE, AudioChannel, AudioPath, Multipath
from pyrsos.sim.audiobench import AudioBench
from pyrsos.state import Phase
from pyrsos.state.records import RecordDone
from pyrsos.transport.runtime import Answer
from tests.codec2 import needs_codec2
from tests.datac_station import DatacStation, datac_station
from tests.sim.test_datac_adapter import RECORD, Station, two
from tests.sim.test_runtime_in_simulation import IM, A, B, cfg

pytestmark = needs_codec2

SID = 0x3A7C51E2


def connected(
    there_db: float, back_db: float, fading: Multipath | None = None
) -> tuple[Simulation, DatacStation, DatacStation, int]:
    sim, channel = Simulation(1), AudioChannel(1)
    channel.set_path(A, B, AudioPath(there_db, multipath=fading))
    channel.set_path(B, A, AudioPath(back_db, multipath=fading))
    bench = AudioBench(sim, channel)
    a, b = datac_station(bench, cfg(A)), datac_station(bench, cfg(B))
    # Nothing is sent in the start-up silence, so the modems need not listen to it.
    ears = [(device, device.listener) for device in bench.devices.values()]
    for device, _ in ears:
        device.listener = None
    for station in (a, b):
        station.runtime.start()
        station.runtime.register_application(IM.app, lambda record: Answer(True))
    sim.run(until_ms=125_000)
    for device, listener in ears:
        device.listener = listener
    sim.run(until_ms=130_000)
    key = a.runtime.connect(B, (IM.app,))
    while a.runtime.sessions[key].state.phase is not Phase.CONNECTED:
        assert sim.now_ms < 200_000
        sim.run(until_ms=sim.now_ms + 1_000)
    return sim, a, b, key


def watch(station: DatacStation) -> list[tuple[int, int]]:
    """(when it was sent, the mode) of every burst that has a data frame."""
    sent: list[tuple[int, int]] = []
    ended = station.adapter._ended

    def noted(job_id: int, at_ms: int) -> None:
        mode, data = station.adapter._playing_data
        if data:
            sent.append((at_ms, mode))
        ended(job_id, at_ms)

    station.adapter._ended = noted  # type: ignore[method-assign]
    return sent


def send(
    sim: Simulation, a: DatacStation, key: int, sizes: list[int], until: Callable[[], bool]
) -> None:
    for n, size in enumerate(sizes):
        assert a.runtime.send_record(key, 1, bytes([n]) * size) is not None
    limit = sim.now_ms + 900_000
    while not until():
        assert sim.now_ms < limit
        sim.run(until_ms=sim.now_ms + 1_000)


def outcomes(station: DatacStation) -> list[str]:
    done = [r for _, _, r in station.runtime.record_results if isinstance(r, RecordDone)]
    return [r.outcome.value for r in done]


@pytest.mark.timeout(600)  # whole stations on the real modem
@pytest.mark.parametrize("fading", [None, MODERATE], ids=["steady", "fading"])
def test_K04_the_first_fast_bursts_lost_then_a_change_of_channel(fading: Multipath | None) -> None:
    # B asks A for the fast mode, and the first bursts in it are lost: A goes back
    # by itself, the records go on in the robust mode, and a later change works.
    sim, a, b, key = connected(15.0, 15.0, fading)
    sent = watch(a)
    lost = 0
    burst = b.adapter._burst

    def lose_the_first(mode: int, received: Received, at_ms: int) -> None:
        nonlocal lost
        if mode == 1 and lost < UNANSWERED:
            lost += 1
            return
        burst(mode, received, at_ms)

    b.adapter._burst = lose_the_first  # type: ignore[method-assign]
    send(sim, a, key, [1_500, 1_500], lambda: len(outcomes(a)) == 2)
    assert outcomes(a) == ["accepted"] * 2
    assert [r.data for _, _, r in b.runtime.received_records] == [
        bytes([n]) * 1_500 for n in (0, 1)
    ]
    modes = [mode for _, mode in sent]
    first = modes.index(1)
    assert modes[first : first + UNANSWERED] == [1] * UNANSWERED and lost == UNANSWERED
    assert modes[first + UNANSWERED] in profile.ROBUST_BURSTS  # back, and heard
    again = first + UNANSWERED + modes[first + UNANSWERED :].index(1)
    assert again < len(modes)
    assert any("confirmed" in what for _, what in a.adapter.rate.log)

    # Now on a channel too narrow for the fast mode: its occupied band goes with it.
    full = tuple(bytes([n]) * 124 for n in range(4))
    data = [LinkFrame(a.runtime.sessions[key].session_id or 0, True, False)]
    a.adapter.link_of = lambda frame: data[0]
    job = TxJob(full, robust=False, pollable_last=False)
    assert a.adapter.audio_hz(job) == profile.MODES[1].audio_hz and a.adapter.fits(job)
    assert a.adapter.airtime_ms(job) == 50 + profile.MODES[1].burst_ms
    a.adapter.permit(frozenset({0}))
    assert a.adapter.audio_hz(job) == profile.MODES[0].audio_hz and not a.adapter.fits(job)
    a.adapter.link_of = a.runtime.link_frame
    before = len(sent)
    send(sim, a, key, [600], lambda: len(outcomes(a)) == 3)
    assert outcomes(a)[-1] == "accepted"
    modes = [mode for _, mode in sent[before:]]
    assert 0 in modes and set(modes) <= set(profile.ROBUST_BURSTS)  # the rest in a short one
    assert a.port.violations == b.port.violations == []


@pytest.mark.timeout(600)
def test_an_uneven_link_is_fast_one_way_only() -> None:
    # B hears A at 15 dB, and A hears B at 1 dB.
    sim, a, b, key = connected(15.0, 1.0)
    from_a, from_b = watch(a), watch(b)
    send(sim, a, key, [1_200, 1_200], lambda: len(outcomes(a)) == 2)
    peer = b.runtime.session_for(a.runtime.sessions[key].session_id or 0)
    assert peer is not None
    send(sim, b, peer.key, [900], lambda: len(outcomes(b)) == 1)
    assert outcomes(a) == ["accepted"] * 2 and outcomes(b) == ["accepted"]
    assert 1 in {mode for _, mode in from_a} and 1 not in {mode for _, mode in from_b}


# ------------------------------------------------------------- the adapter alone


def linked(**kw: bool) -> tuple[Simulation, Station, Station]:
    sim, a, b = two()
    for station in (a, b):
        station.adapter.link_of = lambda frame: LinkFrame(SID, True, True, **kw)
    return sim, a, b


def test_rate_items_ride_on_a_robust_burst_and_count_only_with_their_session() -> None:
    sim, a, b = linked()
    for transaction, expected in ((9, 1), (10, 0)):  # next to a frame of its session, or not
        request = RateItem(RateCode.REQUEST, SID, transaction, 0, 1)
        a.adapter.rate.due = lambda session_id: 1  # type: ignore[method-assign]
        a.adapter.rate.take_items = lambda session_id, r=request: (r,)  # type: ignore[method-assign]
        a.submit(RECORD)
        sim.run(until_ms=sim.now_ms + 5_000)
        assert b.adapter.rate.mode(SID) == expected
        assert b.frames()[-1].data == RECORD
        b.adapter.rate.restart(SID)
        b.adapter.link_of = lambda frame: LinkFrame(SID + 1, True, True)


def test_a_short_burst_grows_for_a_rate_item_and_keeps_to_the_time_reserved() -> None:
    # Decision 0136: what goes with the frame counts for the mode. What becomes due after
    # the time was reserved waits, since the watchdog would end a longer burst.
    sim, a, b = linked()
    small = bytes([1]) * 24
    job = TxJob((small,), robust=True, pollable_last=False)
    asks = a.adapter.rate
    assert a.adapter.airtime_ms(job) == 50 + profile.MODES[5].burst_ms
    for _ in range(4):
        asks.data(SID, 0, 9.0)
    assert asks.due(SID) == 1
    a.submit_job(job)  # reserved before
    sim.run(until_ms=sim.now_ms + 5_000)
    assert [f.mode for f in b.frames()] == [5]
    assert asks.due(SID) == 1 and b.adapter.rate.mode(SID) == 0

    again = TxJob((small,), robust=True, pollable_last=False)
    assert a.adapter.airtime_ms(again) == 50 + profile.MODES[4].burst_ms
    a.submit_job(again)
    sim.run(until_ms=sim.now_ms + 5_000)
    assert [f.mode for f in b.frames()] == [5, 4]
    assert b.adapter.rate.mode(SID) == 1  # the request arrived


def test_short_bursts_count_for_the_rate_as_the_robust_mode() -> None:
    sim, a, b = linked()
    for _ in range(4):
        a.submit(bytes([1]) * 20)
        sim.run(until_ms=sim.now_ms + 3_000)
    assert {f.mode for f in b.frames()} == {5}
    (item,) = b.adapter.rate.take_items(SID)
    assert (item.code, item.current_mode, item.requested_mode) == (RateCode.REQUEST, 0, 1)
    # One that does not decode says nothing about the fast mode.
    b.adapter.rate.data(SID, 1, 9.0)
    for _ in range(3):
        b.adapter._burst(5, Received(None, 0, 9.0), sim.now_ms)
    assert b.adapter.rate._links[SID].receiving.asked is None


def test_rate_items_wait_when_the_block_is_full() -> None:
    sim, a, b = linked()
    a.adapter.rate.due = lambda session_id: 1  # type: ignore[method-assign]
    asked = []
    a.adapter.rate.take_items = lambda session_id: asked.append(1) or ()  # type: ignore[method-assign]
    a.submit(bytes(124))
    sim.run(until_ms=sim.now_ms + 5_000)
    assert asked == [] and len(b.frames()) == 1


def test_the_mode_of_a_data_burst() -> None:
    _, a, _ = linked()
    fast = a.adapter
    fast.rate.item(RateItem(RateCode.REQUEST, SID, 1, 0, 1))
    full, small = bytes([1]) * 124, bytes([1]) * 40

    def mode(*frames: bytes, robust: bool = False) -> int:
        return fast._mode(TxJob(frames, robust=robust, pollable_last=False))

    assert mode(full, full) == 1
    assert mode(full) == mode(small, small) == 0  # it fits the shorter burst
    assert mode(full, full, robust=True) == 0
    # A burst for two sessions goes in a mode that both have.
    fast.link_of = lambda frame: LinkFrame(SID if frame == full else 5, True, False)
    assert mode(full, small, small) == 0
    fast.link_of = lambda frame: LinkFrame(SID, True, False, restart=True)
    assert mode(full, full) == 0  # the session lost its link
    fast.link_of = lambda frame: None
    assert mode(full, full) == 0  # nobody's frame


def test_a_burst_lost_to_a_collision_is_known_from_one_lost_to_noise() -> None:
    def failures(interferer: bool) -> list[tuple[int, bool]]:
        sim, channel = Simulation(3), AudioChannel(3)
        channel.set_path("A", "B", AudioPath(12.0 if interferer else 0.0))
        channel.set_path("C", "B", AudioPath(14.0))
        bench = AudioBench(sim, channel)
        a, b, c = (Station(bench, name, 0, mode) for name, mode in (("A", 1), ("B", 0), ("C", 0)))
        found: list[tuple[int, bool]] = []
        b.adapter.rate.failed = lambda mode, collided: found.append((mode, collided))  # type: ignore[method-assign]
        for _ in range(3):
            sim.run(until_ms=sim.now_ms + 6_000)
            a.submit(bytes([1]) * 124, bytes([2]) * 124, robust=False)
            sim.run(until_ms=sim.now_ms + 1_500)
            if interferer:
                c.submit(RECORD)
        sim.run(until_ms=sim.now_ms + 6_000)
        return [f for f in found if f[0] == 1]

    collisions, noise = failures(True), failures(False)
    assert collisions and all(collided for _, collided in collisions)
    assert noise and not any(collided for _, collided in noise)
