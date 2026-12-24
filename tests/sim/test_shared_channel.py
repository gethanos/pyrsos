# SPDX-License-Identifier: AGPL-3.0-or-later
"""The runtime's shared-channel measure: decision 0107 point 2."""

from dataclasses import replace

from pyrsos.codec import ProfileRef
from pyrsos.codec.registry import Capability
from pyrsos.sim import PathModel, Simulation
from pyrsos.state import AppSupport, Phase, StationConfig
from pyrsos.transport.runtime import RuntimeConfig
from tests.sim_runtime import runtime_station, waits

SIM = ProfileRef(0x8001, 1)
IM = AppSupport(ProfileRef(0x0001, 1))


def busy_pairs(pairs: list[tuple[str, str]], seed: int = 3) -> dict[str, object]:
    """Pairs on one clean channel, every station hearing every other, each
    initiator sending records for five minutes."""
    sim = Simulation(seed, PathModel(snr_db=20.0))
    stations = {}
    for call in [c for pair in pairs for c in pair]:
        cfg = RuntimeConfig(
            StationConfig(call, (SIM,), Capability.DATAGRAM, 20_000, 64), (IM,), auto_accept=True
        )
        stations[call] = runtime_station(sim, cfg)
        stations[call].runtime.start()
    sim.run(until_ms=130_000)
    keys = {}
    for init, resp in pairs:
        keys[init] = stations[init].runtime.connect(resp, (IM.app,))
        sim.run(until_ms=sim.now_ms + waits(60_000))
    for init, _ in pairs:
        rt = stations[init].runtime
        assert rt.sessions[keys[init]].state.phase is Phase.CONNECTED
        for n in range(20):
            rt.send_record(keys[init], 1, bytes([n]) * 200)
    sim.run(until_ms=sim.now_ms + 300_000)
    return {call: st.runtime for call, st in stations.items()}


def test_a_lone_pair_never_counts_its_own_traffic_as_a_shared_channel() -> None:
    runtimes = busy_pairs([("SV1TEU", "QD1ABC")])
    assert not any(rt._channel_shared() for rt in runtimes.values())  # type: ignore[attr-defined]


def test_another_pairs_decoded_traffic_makes_the_channel_shared() -> None:
    runtimes = busy_pairs([("SV1TEU", "QD1ABC"), ("QE1XYZ", "QF1XYZ")])
    assert all(rt._channel_shared() for rt in runtimes.values())  # type: ignore[attr-defined]


def test_bytes_that_do_not_decode_are_never_counted() -> None:
    runtimes = busy_pairs([("SV1TEU", "QD1ABC")])
    rt = runtimes["SV1TEU"]
    rt.receive(b"\x00\x01noise")  # type: ignore[attr-defined]
    assert not rt._external  # type: ignore[attr-defined]


def test_what_was_heard_on_the_old_frequency_does_not_count_after_a_retune() -> None:
    from tests.sim.test_qsy_runtime import TO_WORKING, WORKING, cfg, pair

    sim, a, _, key = pair()
    c, d = runtime_station(sim, cfg("QK1A")), runtime_station(sim, cfg("QK2B"))
    c.runtime.start()
    d.runtime.start()
    sim.run(until_ms=sim.now_ms + 130_000)
    busy = c.runtime.connect("QK2B", (IM.app,))  # another pair, staying on the calling frequency
    sim.run(until_ms=sim.now_ms + waits(60_000))
    for n in range(20):
        c.runtime.send_record(busy, 1, bytes([n]) * 200)
    sim.run(until_ms=sim.now_ms + 120_000)
    assert a.runtime._channel_shared()  # type: ignore[attr-defined]
    session = a.runtime.sessions[key]
    session.records = replace(session.records, loss=0.5)  # this session had seen losses
    a.runtime.move(key, TO_WORKING)
    sim.run(until_ms=sim.now_ms + waits(180_000))
    assert a.runtime.dial_hz == WORKING
    assert not a.runtime._channel_shared()  # type: ignore[attr-defined]
    # The session's own loss estimate is not the station's history: it moves with it.
    assert a.runtime.sessions[key].records.loss == 0.5


def test_the_sender_learns_the_channel_state_before_every_pacing_decision() -> None:
    from pyrsos.codec import Frame, SessionHeader
    from pyrsos.codec.frames import RecordSingle
    from pyrsos.codec.registry import FrameType
    from pyrsos.state import ChannelShared, FrameNotSent, FrameSent, LinkResumed, TimerFired

    rt = busy_pairs([("SV1TEU", "QD1ABC")])["SV1TEU"]
    frame = Frame(
        SessionHeader(FrameType.RECORD_SINGLE, 1, 1, False, True), RecordSingle(1, 0, b"x")
    )
    for event in (TimerFired("ack:1:0", 0), FrameSent(frame), FrameNotSent(frame), LinkResumed()):
        rt._events.clear()  # type: ignore[attr-defined]
        rt._post(("records", 1), event)  # type: ignore[attr-defined]
        assert [type(e) for _, e in rt._events] == [ChannelShared, type(event)]  # type: ignore[attr-defined]
