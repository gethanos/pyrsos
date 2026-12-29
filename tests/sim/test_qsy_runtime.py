# SPDX-License-Identifier: AGPL-3.0-or-later
"""QSY in the station runtime, two stations in simulation (T6.4; decisions 0101 to
0103): routing, the send rule in Phase.QSY, the station's frequency, and the
hand-offs back to the session. The scenarios Q01 to Q03 over many seeds are T6.4's
next step."""

from dataclasses import replace
from types import MappingProxyType

import pytest

from pyrsos.codec import DecodeContext, ProfileRef, decode_body, decode_envelope
from pyrsos.codec.frames import QsyCandidate, QsyCommit, Resume
from pyrsos.codec.registry import Capability, FrameType, ResumeCause
from pyrsos.sim import Simulation
from pyrsos.state import AppSupport, Phase, QsyConfig, StationConfig
from pyrsos.transport.runtime import RuntimeConfig, StationRuntime
from tests.sim_runtime import (
    BAND_HZ,
    CHANNEL_PROFILE,
    DIAL_HZ,
    PASSBAND_HZ,
    RuntimeStation,
    runtime_station,
    waits,
)

SIM = ProfileRef(0x8001, 1)
IM = AppSupport(ProfileRef(0x0001, 1))
A, B, C = "SV1TEU", "QD1ABC", "QK1A"
CTX = DecodeContext(256, 128)
WORKING, THIRD = 7_150_000, 7_160_000
TO_WORKING = (QsyCandidate(WORKING, CHANNEL_PROFILE),)
QSY = QsyConfig(
    discovery_hz=DIAL_HZ,
    passband_hz=PASSBAND_HZ,
    credit=64,
    reachable_hz=(BAND_HZ,),
    authorized=frozenset({CHANNEL_PROFILE}),
    bands_hz=MappingProxyType({CHANNEL_PROFILE: (BAND_HZ,)}),
)
# Quiesce, PROPOSE, the delay, retune and rendezvous, with room: 49.5 s of delay on Pyrsos-SIM.
MOVE_MS = waits(180_000)


def cfg(call: str, qsy: QsyConfig = QSY) -> RuntimeConfig:
    station = StationConfig(call, (SIM,), Capability.DATAGRAM | Capability.QSY, 4096, 64)
    return RuntimeConfig(station, (IM,), auto_accept=True, qsy=qsy)


def pair(
    seed: int = 1, b_qsy: QsyConfig = QSY, a_qsy: QsyConfig = QSY
) -> tuple[Simulation, RuntimeStation, RuntimeStation, int]:
    sim = Simulation(seed)
    a, b = runtime_station(sim, cfg(A, a_qsy)), runtime_station(sim, cfg(B, b_qsy))
    a.runtime.start()
    b.runtime.start()
    sim.run(until_ms=130_000)
    key = a.runtime.connect(B, (IM.app,))
    sim.run(until_ms=sim.now_ms + waits(60_000))
    assert a.runtime.sessions[key].state.phase is Phase.CONNECTED
    return sim, a, b, key


def peer_session(a: RuntimeStation, b: RuntimeStation, key: int) -> object:
    session = b.runtime.session_for(a.runtime.sessions[key].session_id or 0)
    assert session is not None
    return session


def kinds(rt: StationRuntime) -> list[str]:
    return [n.kind for _, _, n in rt.notes]


def sent(sim: Simulation, call: str, after: int = 0) -> list[tuple[int, object]]:
    out = []
    for r in sim.capture.records:
        if r["station"] == call and r["dir"] == "tx" and r["t"] >= after:
            raw = decode_envelope(bytes.fromhex(r["frame"]), CTX)
            out.append((r["t"], decode_body(raw.header.type, raw.payload)))
    return out


def test_a_session_moves_and_returns_to_discovery_when_it_closes() -> None:
    sim, a, b, key = pair()
    a.runtime.move(key, TO_WORKING)
    sim.run(until_ms=sim.now_ms + MOVE_MS)
    session, other = a.runtime.sessions[key], peer_session(a, b, key)
    assert session.state.phase is Phase.CONNECTED and other.state.phase is Phase.CONNECTED  # type: ignore[attr-defined]
    assert a.runtime.dial_hz == WORKING and b.runtime.dial_hz == WORKING
    assert "qsy_moved" in kinds(a.runtime) and "qsy_moved" in kinds(b.runtime)
    assert sim.channel.dial_at(A, sim.now_ms) == WORKING == sim.channel.dial_at(B, sim.now_ms)
    a.runtime.disconnect(key)
    sim.run(until_ms=sim.now_ms + waits(60_000))
    assert a.runtime.dial_hz == DIAL_HZ and b.runtime.dial_hz == DIAL_HZ  # 0101 point 19
    assert a.port.violations == [] and b.port.violations == []


def test_held_session_frames_wait_without_blocking_the_transaction() -> None:
    """Regression: in Phase.QSY a session's frames are held, but the QSY frames,
    which are session-envelope too, go out (decision 0101 point 10)."""
    sim, a, b, key = pair()
    channel = a.runtime.sessions[key].channels.open_numbers()[0]  # type: ignore[union-attr]
    lost_until = sim.now_ms + waits(20_000)
    b.port.drop_rx = lambda data: sim.now_ms < lost_until  # the record goes unanswered
    record = a.runtime.send_record(key, channel, b"held over the move")
    assert record is not None
    a.runtime.move(key, TO_WORKING)
    assert a.runtime.send_record(key, channel, b"not now") is None  # quiescing (point 1)
    sim.run(until_ms=sim.now_ms + MOVE_MS)
    assert a.runtime.dial_hz == WORKING and b.runtime.dial_hz == WORKING
    assert [r for r in a.runtime.record_results if getattr(r[2], "record_id", None) == record]
    delivered = [rec.data for _, _, rec in b.runtime.received_records]
    assert delivered == [b"held over the move"]  # after the move, on the new frequency


def test_a_responder_that_cannot_reach_rejects_and_nothing_moves() -> None:
    sim, a, b, key = pair(b_qsy=replace(QSY, reachable_hz=()))
    a.runtime.move(key, TO_WORKING)
    sim.run(until_ms=sim.now_ms + waits(60_000))
    assert ("qsy_rejected", 3) in [(n.kind, n.reason) for _, _, n in a.runtime.notes]
    assert a.runtime.dial_hz == DIAL_HZ == b.runtime.dial_hz
    assert a.runtime.sessions[key].state.phase is Phase.CONNECTED
    assert peer_session(a, b, key).state.phase is Phase.CONNECTED  # type: ignore[attr-defined]


def test_an_operator_moves_a_session_where_his_station_would_not_go_by_itself() -> None:
    # Decision 0127. His station states no range, so it accepts no proposal of another.
    sim, a, b, key = pair(a_qsy=replace(QSY, reachable_hz=()))
    a.runtime.move(key, TO_WORKING)
    sim.run(until_ms=sim.now_ms + MOVE_MS)
    assert a.runtime.dial_hz == WORKING == b.runtime.dial_hz
    assert a.runtime.sessions[key].state.phase is Phase.CONNECTED
    assert a.port.violations == [] and b.port.violations == []


def test_a_failed_rendezvous_recovers_on_discovery_with_resume_cause_1() -> None:
    sim, a, b, key = pair()
    b.port.fail_retune = lambda dial: dial == WORKING  # B never gets there
    moved_at = sim.now_ms
    a.runtime.move(key, TO_WORKING)
    sim.run(until_ms=sim.now_ms + MOVE_MS + waits(60_000))
    resumes = [body for _, body in sent(sim, A, moved_at) if isinstance(body, Resume)]
    assert resumes and all(r.cause is ResumeCause.QSY_FAILURE for r in resumes)
    assert a.runtime.dial_hz == DIAL_HZ == b.runtime.dial_hz
    assert a.runtime.sessions[key].state.phase is Phase.CONNECTED
    assert peer_session(a, b, key).state.phase is Phase.CONNECTED  # type: ignore[attr-defined]
    assert "qsy_rendezvous_failed" in kinds(a.runtime)


def test_a_failed_return_strands_the_station_silent() -> None:
    sim, a, b, key = pair()
    b.port.fail_retune = lambda dial: dial == WORKING
    a.port.fail_retune = lambda dial: dial == DIAL_HZ  # nor can A get back
    a.runtime.move(key, TO_WORKING)
    sim.run(until_ms=sim.now_ms + MOVE_MS)
    assert a.runtime.stranded and a.runtime.dial_hz == WORKING
    stranded_at = next(t for t, note in a.runtime.log if note.startswith("stranded"))
    sim.run(until_ms=sim.now_ms + 600_000)
    assert [body for _, body in sent(sim, A, stranded_at)] == []  # point 7: nothing at all


def test_a_repeated_commit_names_the_same_instant() -> None:
    """Spec 12.3: the runtime sets a repeat's remaining delay at TX time, from the
    instant the first COMMIT on the air fixed (decision 0103)."""
    sim, a, b, key = pair()
    a.port.drop_rx = lambda data: decode_envelope(data, CTX).header.type == FrameType.QSY_COMMIT_ACK
    a.runtime.move(key, TO_WORKING)
    sim.run(until_ms=sim.now_ms + MOVE_MS)
    commits = []
    for r in sim.capture.records:
        if r["station"] == A and r["dir"] == "tx":
            data = bytes.fromhex(r["frame"])
            raw = decode_envelope(data, CTX)
            if raw.header.type == FrameType.QSY_COMMIT:
                body = decode_body(raw.header.type, raw.payload)
                assert isinstance(body, QsyCommit)
                completion = r["t"] + a.port.on_air_ms(data, True) - 50  # capture: on-air start
                commits.append(completion + body.remaining_delay_100ms * 100)
    assert len(commits) == 4  # all three repeats went out: no COMMIT_ACK was heard
    assert max(commits) - min(commits) < 100  # one instant, to the 100 ms unit
    assert "qsy_timing_mismatch" not in kinds(b.runtime)
    assert a.runtime.dial_hz == WORKING == b.runtime.dial_hz


def test_a_request_heard_off_discovery_is_ignored() -> None:
    sim, a, b, key = pair()
    a.runtime.move(key, TO_WORKING)
    sim.run(until_ms=sim.now_ms + MOVE_MS)
    c = runtime_station(sim, cfg(C))
    c.runtime.start()
    c.port.retune(WORKING)  # C sits on the working frequency
    sim.run(until_ms=sim.now_ms + 130_000)
    c.runtime.connect(A, (IM.app,))
    sim.run(until_ms=sim.now_ms + waits(60_000))
    assert any("off the discovery frequency" in note for _, note in a.runtime.log)
    assert len(a.runtime.sessions) == 1  # the moved session only


@pytest.mark.parametrize("called", [A, B])
def test_a_request_heard_while_a_session_moves_is_ignored(called: str) -> None:
    """Regression: both stations are still on the discovery frequency while the QSY
    frames are exchanged; a request heard then opened a second session there
    (decision 0101 point 16)."""
    sim, a, b, key = pair()
    c = runtime_station(sim, cfg(C))
    c.runtime.start()
    sim.run(until_ms=sim.now_ms + 130_000)
    a.runtime.move(key, TO_WORKING)
    sim.run(until_ms=sim.now_ms + waits(12_000))
    station = {A: a, B: b}[called]
    assert [s.state.phase for s in station.runtime.sessions.values()] == [Phase.QSY]
    assert station.runtime.dial_hz == DIAL_HZ
    c.runtime.connect(called, (IM.app,))
    # Its first request may meet another burst, so it can take a repeat to be heard.
    while not any(f"request from {C}" in note for _, note in station.runtime.log):
        assert station.runtime.dial_hz == DIAL_HZ, "not heard before the move"
        sim.run(until_ms=sim.now_ms + 500)
    assert len(station.runtime.sessions) == 1  # the moving session only
    sim.run(until_ms=sim.now_ms + MOVE_MS)
    assert a.runtime.dial_hz == WORKING == b.runtime.dial_hz  # the move went on


def test_a_moved_session_recovers_on_its_working_frequency() -> None:
    """Regression: RESUME uses the discovery envelope but belongs to its session, so
    it goes out on the working frequency, where a moved session recovers (decision
    0101 point 19); it was held there as a discovery frame (decision 0104)."""
    sim, a, b, key = pair()
    a.runtime.move(key, TO_WORKING)
    sim.run(until_ms=sim.now_ms + MOVE_MS)
    assert a.runtime.dial_hz == WORKING == b.runtime.dial_hz
    b.port.drop_rx = lambda data: True  # B hears nothing: A loses the link
    lost_at = sim.now_ms
    for _ in range(120):
        lost_at = sim.now_ms
        sim.run(until_ms=sim.now_ms + 10_000)
        if a.runtime.sessions[key].state.phase is Phase.LINK_RECOVERY:
            break
    assert a.runtime.sessions[key].state.phase is Phase.LINK_RECOVERY
    b.port.drop_rx = None
    sim.run(until_ms=sim.now_ms + waits(120_000))
    resumes = [body for _, body in sent(sim, A, lost_at) if isinstance(body, Resume)]
    assert resumes and all(r.cause is ResumeCause.LINK_LOSS for r in resumes)
    assert a.runtime.sessions[key].state.phase is Phase.CONNECTED
    assert a.runtime.dial_hz == WORKING == b.runtime.dial_hz  # recovered where it was


def test_a_station_silent_after_a_failed_return_goes_on_where_the_operator_works() -> None:
    """Decision 0133: the operator brings the radio back, or has the station call on
    another frequency, and its silence ends."""
    sim, a, b, key = pair()
    a.port.fail_retune = lambda dial_hz: True  # neither the move nor the return
    a.runtime.move(key, TO_WORKING)
    # He comes back before the session is given up, whatever the modem's bursts take.
    sim.run(until_ms=sim.now_ms + waits(80_000))
    assert a.runtime.stranded and not a.runtime.moving
    a.runtime.calls_on(DIAL_HZ)
    assert not a.runtime.stranded and a.runtime.dial_hz == DIAL_HZ
    since = sim.now_ms
    sim.run(until_ms=sim.now_ms + MOVE_MS)
    assert sent(sim, A, since)
    assert a.runtime.sessions[key].state.phase is not Phase.QSY


def test_a_transaction_is_under_way_until_both_ends_of_it() -> None:
    sim, a, b, key = pair()
    assert not a.runtime.moving and not b.runtime.moving
    a.runtime.move(key, TO_WORKING)
    sim.run(until_ms=sim.now_ms + waits(30_000))
    assert a.runtime.moving and b.runtime.moving
    sim.run(until_ms=sim.now_ms + MOVE_MS)
    assert "qsy_moved" in kinds(a.runtime)
    assert not a.runtime.moving and not b.runtime.moving


def test_a_new_calling_frequency_does_not_change_where_an_open_session_meets_its_peer() -> None:
    """Decisions 0101 and 0133: a move that fails returns a session to the
    frequency both sides know; the operator's new choice holds for the station once that
    session is over."""
    sim, a, b, key = pair()
    a.runtime.move(key, TO_WORKING)
    sim.run(until_ms=sim.now_ms + MOVE_MS)
    assert a.runtime.dial_hz == WORKING == b.runtime.dial_hz
    a.runtime.calls_on(WORKING)  # the session stays: it is there already
    b.port.fail_retune = lambda dial_hz: dial_hz != DIAL_HZ
    a.runtime.move(key, (QsyCandidate(THIRD, CHANNEL_PROFILE),))
    sim.run(until_ms=sim.now_ms + MOVE_MS + waits(60_000))
    assert a.runtime.sessions[key].state.phase is Phase.CONNECTED
    assert a.runtime.dial_hz == DIAL_HZ == b.runtime.dial_hz
    a.runtime.disconnect(key)
    sim.run(until_ms=sim.now_ms + waits(60_000))
    assert a.runtime.dial_hz == WORKING and b.runtime.dial_hz == DIAL_HZ
