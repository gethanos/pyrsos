# SPDX-License-Identifier: AGPL-3.0-or-later
"""A call the operator sends although the busy detector says busy (decision 0130)."""

from dataclasses import replace

from pyrsos.codec.registry import FrameType
from pyrsos.link_api import AdapterEvent, Health, HealthEvent
from pyrsos.sim import Simulation
from pyrsos.state import Phase
from tests.sim.test_burst_not_keyed import stations, types
from tests.sim.test_runtime_in_simulation import A
from tests.sim_runtime import RuntimeStation

CALLED = "QK1A"  # nobody answers


def noise(station: RuntimeStation) -> None:
    """From now on the station's detector never calls the channel quiet."""
    port = station.port

    def heard(event: AdapterEvent) -> None:
        if isinstance(event, HealthEvent) and event.health is Health.READY:
            event = replace(event, health=Health.BUSY)
        port.on_event(event)

    station.adapter.listener = heard
    heard(HealthEvent(Health.READY, at_ms=station.adapter.clock.monotonic_ms()))


def sent(sim: Simulation, since: int) -> list[FrameType]:
    """What A sent after the first ``since`` records of the capture."""
    return [
        ftype
        for r in sim.capture.records[since:]
        if r["station"] == A and r["dir"] == "tx"
        for ftype in types((bytes.fromhex(r["frame"]),))
    ]


def test_one_call_goes_out_and_neither_its_repeats_nor_a_sessions_traffic() -> None:
    sim, a, _, key = stations()
    noise(a)
    start, before = sim.now_ms, len(sim.capture.records)
    call = a.runtime.connect(CALLED)
    a.runtime.send_record(key, 1, b"waits for a quiet channel")
    sim.run(until_ms=start + 10_000)
    assert sent(sim, before) == []
    assert a.port.send_anyway(call)
    sim.run(until_ms=start + 45_000)
    assert sent(sim, before) == [FrameType.SESSION_REQUEST]
    assert a.controller.inhibited is None
    assert a.port.send_anyway(call)  # each press is one transmission
    sim.run(until_ms=start + 75_000)
    assert sent(sim, before) == [FrameType.SESSION_REQUEST] * 2


def test_only_a_call_that_nobody_answered_yet_can_be_sent_so() -> None:
    sim, a, b, key = stations()
    assert not a.port.send_anyway(key)  # a session
    assert not b.port.send_anyway(next(iter(b.runtime.sessions)))  # the called station's
    assert not a.port.send_anyway(99)


def test_the_word_ends_with_the_call() -> None:
    # The call is given up before it could go out; the session's traffic still waits,
    # and goes on when the channel is quiet.
    sim, a, _, key = stations()
    noise(a)
    start, before = sim.now_ms, len(sim.capture.records)
    call = a.runtime.connect(CALLED)
    assert a.port.send_anyway(call)
    a.runtime.leave(call)
    a.runtime.send_record(key, 1, b"a message")
    sim.run(until_ms=start + 20_000)
    assert sent(sim, before) == [] and a.port._anyway is None
    a.adapter.listener = a.port.on_event
    a.port.on_event(HealthEvent(Health.READY, at_ms=a.adapter.clock.monotonic_ms()))
    sim.run(until_ms=start + 60_000)
    assert FrameType.RECORD_SINGLE in sent(sim, before)
    assert a.runtime.sessions[key].state.phase is Phase.CONNECTED


def test_a_pause_ends_it() -> None:
    sim, a, _, _ = stations()
    noise(a)
    start, before = sim.now_ms, len(sim.capture.records)
    call = a.runtime.connect(CALLED)
    a.controller.holds.add("pause")
    assert a.port.send_anyway(call)
    sim.run(until_ms=start + 10_000)
    a.controller.holds.clear()
    sim.run(until_ms=start + 25_000)
    assert sent(sim, before) == [] and a.port._anyway is None


def test_a_frame_that_waits_in_front_does_not_hold_the_call_back() -> None:
    # Decision 0160: a beacon, or another call, was tried first, was refused because the
    # channel was busy, and was tried again and again.
    sim, a, _, _ = stations()
    noise(a)
    start, before = sim.now_ms, len(sim.capture.records)
    a.runtime.connect("QK2B")
    call = a.runtime.connect(CALLED)
    assert a.port.send_anyway(call)
    sim.run(until_ms=start + 10_000)
    assert sent(sim, before) == [FrameType.SESSION_REQUEST]
    assert a.port._anyway is None and a.controller.inhibited is None


def test_a_call_sent_as_its_time_runs_out_still_goes() -> None:
    # Decision 0160: after 30 s on a busy channel a try is given up (spec 6.2). The
    # operator's word came two seconds before that, and the call was dropped all the same.
    sim, a, _, _ = stations()
    noise(a)
    start, before = sim.now_ms, len(sim.capture.records)
    call = a.runtime.connect(CALLED)
    while not any("not sent" in what for _, what in a.runtime.log):
        sim.run(until_ms=sim.now_ms + 100)
    limit = sim.now_ms - start
    for early in (50, 1_000, 2_000):
        sim, a, _, _ = stations()
        noise(a)
        start, before = sim.now_ms, len(sim.capture.records)
        call = a.runtime.connect(CALLED)
        sim.run(until_ms=start + limit - early)
        assert a.port.send_anyway(call)
        sim.run(until_ms=start + limit + 5_000)
        assert sent(sim, before) == [FrameType.SESSION_REQUEST], early
