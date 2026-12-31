# SPDX-License-Identifier: AGPL-3.0-or-later
"""The station runtime driven by the simulator in virtual time (T3.6)."""

from dataclasses import replace

import pytest

from pyrsos.adapters.sim import profile as sim_profile
from pyrsos.codec import DecodeContext, DiscoveryHeader, ProfileRef, SessionHeader, decode_envelope
from pyrsos.codec.registry import Capability, FrameType
from pyrsos.codec.tlv import LinkProfiles
from pyrsos.sim import Simulation
from pyrsos.state import AppSupport, BeaconConfig, Outcome, Phase, StationConfig
from pyrsos.transport.runtime import CLOSED_LINGER_MS, RuntimeConfig
from tests.sim_runtime import RuntimeStation, on_the_modem, runtime_station

SIM = ProfileRef(0x8001, 1)
IM = AppSupport(ProfileRef(0x0001, 1))
A, B = "SV1TEU", "QD1ABC"
CTX = DecodeContext(256, 128)


def cfg(call: str, auto: bool = True, **kw: object) -> RuntimeConfig:
    station = StationConfig(call, (SIM,), Capability.DATAGRAM, 4096, 64)
    return RuntimeConfig(station, (IM,), auto_accept=auto, **kw)  # type: ignore[arg-type]


def pair(
    seed: int = 1, b_auto: bool = True, **kw: object
) -> tuple[Simulation, RuntimeStation, RuntimeStation]:
    sim = Simulation(seed)
    a, b = runtime_station(sim, cfg(A, **kw)), runtime_station(sim, cfg(B, b_auto, **kw))
    a.runtime.start()
    b.runtime.start()
    return sim, a, b


def kinds(station: RuntimeStation) -> list[str]:
    return [n.kind for _, _, n in station.runtime.notes]


def sent_types(sim: Simulation, station: str, after: int = 0) -> list[FrameType]:
    return [
        decode_envelope(bytes.fromhex(r["frame"]), CTX).header.type
        for r in sim.capture.records
        if r["station"] == station and r["dir"] == "tx" and r["t"] >= after
    ]


def connected(sim: Simulation, a: RuntimeStation, b: RuntimeStation) -> int:
    key = a.runtime.connect(B, (IM.app,))
    sim.run(until_ms=sim.now_ms + 60_000)
    assert a.runtime.sessions[key].state.phase is Phase.CONNECTED
    return key


def test_two_stations_connect_open_a_channel_and_disconnect() -> None:
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    session = a.runtime.sessions[key]
    assert session.channels is not None and session.channels.open_numbers() == [1]
    other = b.runtime.session_for(session.session_id or 0)
    assert other is not None and other.state.phase is Phase.CONNECTED
    assert a.runtime.presence.reachable(B, a.runtime.now())
    a.runtime.disconnect(key)
    sim.run(until_ms=sim.now_ms + 30_000)
    assert session.state.phase is Phase.CLOSED and other.state.phase is Phase.CLOSED
    assert a.port.violations == [] and b.port.violations == []


@pytest.mark.parametrize("why", ["declined", "busy", "no common link profile"])
def test_a_refused_request_is_answered_at_once(why: str) -> None:
    # Decision 0126: the first request is answered, not a repeat of it.
    sim, a, b = pair(b_auto=why != "declined")
    if why == "busy":
        b.runtime.cfg = replace(b.runtime.cfg, max_sessions=0)
    sim.run(until_ms=130_000)
    if why == "no common link profile":
        a.runtime.cfg = replace(
            a.runtime.cfg,
            station=replace(a.runtime.cfg.station, link_profiles=(ProfileRef(0x80FF, 1),)),
        )
    a.runtime.connect(B, (IM.app,))
    while why == "declined" and "request" not in kinds(b):
        sim.run(until_ms=sim.now_ms + 100)
    if why == "declined":
        b.runtime.decide(next(iter(b.runtime.sessions)), accept=False)
    sim.run(until_ms=sim.now_ms + 60_000)
    assert kinds(a) == ["rejected"]
    assert sent_types(sim, A) == [FrameType.SESSION_REQUEST]
    assert sent_types(sim, B) == [FrameType.SESSION_REJECT]


def test_same_seed_same_capture() -> None:
    def run(seed: int) -> str:
        sim, a, b = pair(seed)
        sim.run(until_ms=130_000)
        key = connected(sim, a, b)
        sim.run(until_ms=sim.now_ms + 400_000)
        a.runtime.disconnect(key)
        sim.run(until_ms=sim.now_ms + 30_000)
        return sim.capture.dumps()

    assert run(7) == run(7)
    assert run(7) != run(8)


def test_startup_silence_holds_discovery_frames() -> None:
    sim, a, b = pair()
    a.runtime.connect(B, (IM.app,))  # at t=0, inside the silence
    sim.run(until_ms=119_000)
    assert sent_types(sim, A) == []
    sim.run(until_ms=180_000)
    first = min(r["t"] for r in sim.capture.records if r["station"] == A and r["dir"] == "tx")
    assert first >= 120_000 and sent_types(sim, A)[0] is FrameType.SESSION_REQUEST


def test_sequence_numbers_per_space_from_random_starts() -> None:
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    sim.run(until_ms=sim.now_ms + 1_300_000)  # keepalive probes
    frames = [
        decode_envelope(bytes.fromhex(r["frame"]), CTX).header
        for r in sim.capture.records
        if r["station"] == A and r["dir"] == "tx"
    ]
    discovery = [h.sequence for h in frames if isinstance(h, DiscoveryHeader)]
    session = [h.sequence for h in frames if isinstance(h, SessionHeader)]
    assert {h.type for h in frames} >= {FrameType.LINK_PROBE, FrameType.CALLSIGN_ID}
    # Every space counts up by one from its own start (spec 4.4).
    for space in (discovery, session):
        assert all((y - x) % 0x10000 == 1 for x, y in zip(space, space[1:], strict=False))
    assert session[0] != (discovery[-1] + 1) % 0x10000
    del key


def test_operator_decides_when_auto_accept_is_off() -> None:
    sim, a, b = pair(b_auto=False)
    sim.run(until_ms=130_000)
    key = a.runtime.connect(B, (IM.app,))
    sim.run(until_ms=sim.now_ms + 10_000)
    pending = [k for k, s in b.runtime.sessions.items() if s.state.phase is Phase.REQUEST_RECEIVED]
    assert len(pending) == 1 and "request" in kinds(b)
    b.runtime.decide(pending[0], accept=True)
    sim.run(until_ms=sim.now_ms + 20_000)
    assert a.runtime.sessions[key].state.phase is Phase.CONNECTED
    key2 = a.runtime.connect(B, (IM.app,))
    sim.run(until_ms=sim.now_ms + 10_000)
    pending = [k for k, s in b.runtime.sessions.items() if s.state.phase is Phase.REQUEST_RECEIVED]
    b.runtime.decide(pending[0], accept=False, reason=8)
    b.runtime.decide(9_999, accept=True)  # unknown: nothing
    sim.run(until_ms=sim.now_ms + 20_000)
    assert a.runtime.sessions[key2].state.phase is Phase.CLOSED and "rejected" in kinds(a)


def test_final_callsign_id_after_a_normal_close() -> None:
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    a.runtime.disconnect(key)
    closing = sim.now_ms
    sim.run(until_ms=sim.now_ms + 30_000)
    assert FrameType.CALLSIGN_ID in sent_types(sim, A, closing)
    assert FrameType.CALLSIGN_ID in sent_types(sim, B, closing)


def test_final_callsign_id_after_link_loss_goes_through_the_controller() -> None:
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    connected(sim, a, b)
    b.port.drop_rx = lambda frame: True  # B goes deaf: A's link is lost
    lost_at = sim.now_ms
    sim.run(until_ms=sim.now_ms + 600_000)
    assert "unconfirmed_records" in kinds(a)
    closed_at = next(t for t, _, n in a.runtime.notes if n.kind == "unconfirmed_records")
    assert FrameType.CALLSIGN_ID in sent_types(sim, A, closed_at - 1)
    keyed = [t for t, what in a.controller.log if what == "keyed"]
    assert keyed and max(keyed) >= closed_at - 1 and lost_at < closed_at
    assert a.controller.radio.keyed_count == len(sent_types(sim, A))  # every burst keyed once


def test_one_burst_at_a_time_and_duty_cycle_delays() -> None:
    sim = Simulation(3)
    a = runtime_station(sim, cfg(A), duty_fraction=0.003)  # 1.8 s per 10 minutes
    b = runtime_station(sim, cfg(B))
    a.runtime.start()
    b.runtime.start()
    sim.run(until_ms=130_000)
    a.runtime.connect(B, (IM.app,))
    sim.run(until_ms=sim.now_ms + 1_800_000)
    assert any("radio refused: duty_cycle" in what for _, what in a.runtime.log)
    spans = sorted(
        (r["t"], r["t"]) for r in sim.capture.records if r["station"] == A and r["dir"] == "tx"
    )
    assert len({t for t, _ in spans}) == len(spans)  # never two bursts at once
    assert a.controller.policy.duty.used_ms(a.adapter.clock.monotonic_ms()) <= 1_800


def test_timers_of_one_session_never_touch_another() -> None:
    sim = Simulation(4)
    a = runtime_station(sim, cfg(A))
    b = runtime_station(sim, cfg(B))
    c = runtime_station(sim, cfg("QK1A"))
    for s in (a, b, c):
        s.runtime.start()
    sim.run(until_ms=130_000)
    first = a.runtime.connect(B, (IM.app,))
    sim.run(until_ms=sim.now_ms + 40_000)
    second = a.runtime.connect("QK1A", (IM.app,))
    sim.run(until_ms=sim.now_ms + 40_000)
    a.runtime.disconnect(first)  # cancels all of its own timers
    start = sim.now_ms
    sim.run(until_ms=sim.now_ms + 1_300_000)
    assert a.runtime.sessions[second].state.phase is Phase.CONNECTED
    probes = [t for t in sent_types(sim, A, start) if t is FrameType.LINK_PROBE]
    assert probes  # the other session's keepalive still runs
    k1a = next(iter(c.runtime.sessions.values()))
    assert k1a.state.phase is Phase.CONNECTED and "link_lost" not in kinds(c)


def test_closed_sessions_are_dropped_after_the_linger_time() -> None:
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    a.runtime.disconnect(key)
    sim.run(until_ms=sim.now_ms + 20_000)
    assert key in a.runtime.sessions
    sim.run(until_ms=sim.now_ms + CLOSED_LINGER_MS)
    assert key not in a.runtime.sessions


def test_beacons_from_the_runtime_reach_the_other_station() -> None:
    tlvs = (LinkProfiles((SIM,)),)
    beacon = BeaconConfig(A, Capability.DATAGRAM, 1, tlvs)
    sim = Simulation(5)
    a = runtime_station(sim, cfg(A, beacon=beacon, beacons_on=True))
    b = runtime_station(sim, cfg(B))
    a.runtime.start()
    b.runtime.start()
    sim.run(until_ms=400_000)
    assert FrameType.BEACON in sent_types(sim, A)
    assert A in b.runtime.presence.recent(b.runtime.now())


def test_session_sequence_spaces_start_at_zero_in_both_directions() -> None:
    # Spec 4.4 and decision 0036: a session's space starts at 0 in each
    # direction, again for a later session with the same peer.
    sim, a, b = pair(seed=31)
    sim.run(until_ms=130_000)
    for round_ in range(2):
        start = sim.now_ms
        key = connected(sim, a, b)
        sid = a.runtime.sessions[key].session_id
        for station in (A, B):
            first = next(
                h
                for r in sim.capture.records
                if r["station"] == station and r["dir"] == "tx" and r["t"] >= start
                for h in [decode_envelope(bytes.fromhex(r["frame"]), CTX).header]
                if isinstance(h, SessionHeader) and h.session_id == sid
            )
            assert first.sequence == 0, (round_, station)
        a.runtime.disconnect(key)
        sim.run(until_ms=sim.now_ms + 200_000)


def test_a_record_crosses_from_one_runtime_to_the_other_exactly_once() -> None:
    # T4.2: the receiving runtime reassembles the record and hands it to the
    # application once, although the sender, still without RECORD_ACKs until
    # T4.3, retransmits its fragments.
    sim, a, b = pair(seed=32)
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    data = bytes(range(256)) * 4
    assert a.runtime.send_record(key, 1, data) == 0
    sim.run(until_ms=sim.now_ms + 120_000)
    got = [r for _, _, r in b.runtime.received_records]
    assert [(r.channel, r.record_id, r.data) for r in got] == [(1, 0, data)]


def test_records_are_delivered_exactly_once_over_a_lossy_channel() -> None:
    # T4.3: real RECORD_ACKs both ways. Frames are lost, duplicated, reordered
    # and delayed; every record still reaches B's application exactly once and
    # A learns ACCEPTED for each.
    from pyrsos.sim import PathModel
    from pyrsos.state import Outcome, RecordDone

    for seed in range(1, 6):
        model = PathModel(
            loss=0.15,
            delay_ms=200,
            jitter_ms=300,
            duplicate=0.1,
            duplicate_ms=400,
            reorder=0.1,
            reorder_ms=2_000,
        )
        sim = Simulation(seed, model)
        a, b = runtime_station(sim, cfg(A)), runtime_station(sim, cfg(B))
        a.runtime.start()
        b.runtime.start()
        sim.run(until_ms=130_000)
        key = a.runtime.connect(B, (IM.app,))
        sim.run(until_ms=sim.now_ms + 120_000)
        if a.runtime.sessions[key].state.phase is not Phase.CONNECTED:
            continue  # setup itself failed on this seed; M3 covers that
        peer = b.runtime.session_for(a.runtime.sessions[key].session_id or 0)
        assert peer is not None
        records = [bytes([n]) * (100 + 150 * n) for n in range(5)]  # singles and fragments
        for data in records:
            a.runtime.send_record(key, 1, data)
        answered: set[int] = set()
        for _ in range(1_500):
            sim.run(until_ms=sim.now_ms + 1_000)
            for _, _, got in b.runtime.received_records:
                if got.record_id not in answered:
                    answered.add(got.record_id)
                    b.runtime.answer_record(peer.key, got.channel, got.record_id, accepted=True)
            done = [r for _, _, r in a.runtime.record_results if isinstance(r, RecordDone)]
            if len(done) == len(records):
                break
        delivered = [(r.record_id, r.data) for _, _, r in b.runtime.received_records]
        assert sorted(delivered) == list(enumerate(records)), seed  # exactly once each
        outcomes = {
            r.record_id: r.outcome
            for _, _, r in a.runtime.record_results
            if isinstance(r, RecordDone)
        }
        assert outcomes == dict.fromkeys(range(5), Outcome.ACCEPTED), (seed, outcomes)


@pytest.mark.skipif(on_the_modem(), reason="hours of sound; the budget is not the modem's")
def test_a_long_stream_with_alternating_answers_keeps_its_budget() -> None:
    # T4.4: the application accepts every other record and rejects the rest.
    # Both answers release the record's bytes, the receiver's credit returns to
    # its full value, and a stream beyond the 256 KiB reassembly budget never
    # runs out of it.
    from pyrsos.state import Outcome, RecordDone
    from pyrsos.transport.runtime import Answer

    sim = Simulation(33)
    # A full duty cycle: 270 KB at 300 bit/s is hours of airtime in simulation.
    a = runtime_station(sim, cfg(A), duty_fraction=1.0)
    b = runtime_station(sim, cfg(B), duty_fraction=1.0)
    a.runtime.start()
    b.runtime.start()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    peer = b.runtime.session_for(a.runtime.sessions[key].session_id or 0)
    assert peer is not None and peer.receiver is not None and peer.receiver_machine is not None
    full_credit = peer.receiver_machine.credit(peer.receiver)
    b.runtime.register_application(
        IM.app,
        lambda r: Answer(True) if r.record_id % 2 == 0 else Answer(False, 0x91),
    )
    total, size, sent = 270, 1_000, 0  # 270 KB in all

    def finished() -> list[RecordDone]:
        return [r for _, _, r in a.runtime.record_results if isinstance(r, RecordDone)]

    for _ in range(30_000):
        # Up to 16 records in flight: credit keeps new records within the
        # receiver's incomplete-record slots and bytes (decision 0040).
        while sent < total and sent - len(finished()) < 16:
            assert a.runtime.send_record(key, 1, bytes([sent % 256]) * size) == sent
            sent += 1
        sim.run(until_ms=sim.now_ms + 2_000)
        if len(finished()) == total:
            break
    done = finished()
    assert len(done) == total and total * size > 256 * 1024
    for r in done:
        expected = (Outcome.ACCEPTED, None) if r.record_id % 2 == 0 else (Outcome.REJECTED, 0x91)
        assert (r.outcome, r.reason) == expected
    ids = [r.record_id for _, _, r in b.runtime.received_records]
    assert sorted(ids) == list(range(total))  # each delivered once
    assert peer.receiver.held_bytes == 0  # every answer released its bytes
    assert peer.receiver_machine.credit(peer.receiver) == full_credit


def test_bulk_never_starves_interactive() -> None:
    # T4.8: a bulk application keeps 16 records of 2,000 bytes in flight while a
    # chat application sends a short message every minute. Every chat message
    # completes within a bounded time, and the bulk transfer still progresses.
    from pyrsos.state import RecordDone
    from pyrsos.transport.runtime import Answer, Priority

    chat, files = IM.app, ProfileRef(0x0100, 1)
    apps = (IM, AppSupport(files))
    priorities = {chat: Priority.INTERACTIVE, files: Priority.BULK}

    def station_cfg(call: str) -> RuntimeConfig:
        station = StationConfig(call, (SIM,), Capability.DATAGRAM, 100_000, 64)
        return RuntimeConfig(station, apps, auto_accept=True, priorities=priorities)

    sim = Simulation(34)
    a = runtime_station(sim, station_cfg(A), duty_fraction=1.0)
    b = runtime_station(sim, station_cfg(B), duty_fraction=1.0)
    a.runtime.start()
    b.runtime.start()
    sim.run(until_ms=130_000)
    key = a.runtime.connect(B, (chat, files))
    sim.run(until_ms=sim.now_ms + 60_000)
    for app in (chat, files):
        b.runtime.register_application(app, lambda r: Answer(True))
    sent_at: dict[int, int] = {}
    bulk_sent = 0
    for minute in range(20):
        for _ in range(90):
            while (
                bulk_sent
                - sum(
                    1
                    for _, _, r in a.runtime.record_results
                    if isinstance(r, RecordDone) and r.channel == 2
                )
                < 16
            ):
                a.runtime.send_record(key, 2, bytes(2_000))
                bulk_sent += 1
            sim.run(until_ms=sim.now_ms + 1_000)
        rid = a.runtime.send_record(key, 1, f"chat {minute}".encode())
        assert rid is not None
        sent_at[rid] = sim.now_ms
    sim.run(until_ms=sim.now_ms + 120_000)
    chat_done = {
        r.record_id: t
        for t, _, r in a.runtime.record_results
        if isinstance(r, RecordDone) and r.channel == 1
    }
    latencies = [chat_done[rid] - t for rid, t in sent_at.items()]
    assert len(latencies) == 20 and max(latencies) <= 60_000, sorted(latencies)[-3:]
    bulk_done = sum(
        1 for _, _, r in a.runtime.record_results if isinstance(r, RecordDone) and r.channel == 2
    )
    assert bulk_done >= 10  # bulk progressed too (each record is minutes of airtime)


def test_a_probe_is_answered_with_the_record_ack_first() -> None:
    # Spec 5.3, decision 0044: with a final record status pending, a LINK_PROBE
    # gets the RECORD_ACK queued before the LINK_PROBE_REPLY, and the asking
    # station learns the status before it transmits again.
    from pyrsos.codec import Frame, LinkProbe, encode_frame
    from pyrsos.state import Outcome, RecordDone
    from pyrsos.transport.runtime import Answer

    sim, a, b = pair(seed=35)
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    sid = a.runtime.sessions[key].session_id or 0
    peer = b.runtime.session_for(sid)
    assert peer is not None
    # 1. A final status is pending: B's application accepted, A has not heard it.
    deaf = {"on": True}
    a.port.drop_rx = lambda f: deaf["on"]
    b.runtime.register_application(IM.app, lambda r: Answer(True))
    a.runtime.send_record(key, 1, b"status pending")
    sim.run(until_ms=sim.now_ms + 20_000)
    assert b.runtime.received_records and not a.runtime.record_results
    b.runtime._tx.clear()  # whatever B still had queued is gone
    # 2. A LINK_PROBE arrives at B.
    seq = (peer.window.highest or 0) + 1
    b.runtime.receive(
        encode_frame(
            Frame(SessionHeader(FrameType.LINK_PROBE, sid, seq, False, True), LinkProbe(77, 0, 0))
        )
    )
    # 3 and 4. The RECORD_ACK is queued first, the LINK_PROBE_REPLY after it.
    queued = [e.frame.header.type for e in b.runtime._tx]
    assert queued.index(FrameType.RECORD_ACK) < queued.index(FrameType.LINK_PROBE_REPLY)
    # 5. A hears them and learns the status before it transmits again.
    deaf["on"] = False
    a_sent_before = sum(1 for r in sim.capture.records if r["station"] == A and r["dir"] == "tx")
    first_tx_after: list[int] = []
    for _ in range(200):
        sim.run(until_ms=sim.now_ms + 100)
        if a.runtime.record_results and not first_tx_after:
            first_tx_after.append(sim.now_ms)
            break
    tx_after = [r for r in sim.capture.records if r["station"] == A and r["dir"] == "tx"][
        a_sent_before:
    ]
    assert [r for _, _, r in a.runtime.record_results if isinstance(r, RecordDone)] == [
        RecordDone(1, 0, Outcome.ACCEPTED)
    ]
    assert all(r["t"] >= first_tx_after[0] for r in tx_after)


def test_a_request_withdrawn_in_flight_leaves_no_session_on_either_side() -> None:
    # Decision 0046: A gives up right after asking. B still accepts; A ignores the
    # answer, and B's accepted-idle deadline (spec 9.2) closes its side.
    sim, a, b = pair(seed=36)
    sim.run(until_ms=130_000)
    key = a.runtime.connect(B, (IM.app,))

    def request_out() -> bool:
        return any(
            r["station"] == A
            and r["dir"] == "tx"
            and decode_envelope(bytes.fromhex(r["frame"]), CTX).header.type
            is FrameType.SESSION_REQUEST
            for r in sim.capture.records
        )

    while not request_out():  # the request is on the air
        sim.run(until_ms=sim.now_ms + 100)
    a.runtime.disconnect(key)
    assert a.runtime.sessions[key].state.phase is Phase.CLOSED
    sim.run(until_ms=sim.now_ms + 30_000)
    assert any(s.state.phase is not Phase.CLOSED for s in b.runtime.sessions.values())  # B accepted
    sim.run(until_ms=sim.now_ms + 200_000)
    assert all(s.state.phase is Phase.CLOSED for s in b.runtime.sessions.values())
    assert all(s.state.phase is Phase.CLOSED for s in a.runtime.sessions.values())


def test_only_answers_renew_two_way_contact() -> None:
    # Decision 0069: a RECORD_ACK or LINK_PROBE_REPLY from the peer in a connected
    # session is two-way contact; a frame it merely sends is not.
    from pyrsos.codec import DecodeContext, decode_envelope
    from pyrsos.codec.registry import FrameType

    sim = Simulation(91)
    a, b = runtime_station(sim, cfg(A)), runtime_station(sim, cfg(B))
    a.runtime.start()
    b.runtime.start()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    set_up = a.runtime.presence.last_exchanged(B)
    assert set_up is not None
    ctx = DecodeContext(256, 128)
    # B's answers do not reach A from now on; its other frames still do.
    a.port.drop_rx = lambda f: (
        decode_envelope(f, ctx).header.type
        in (
            FrameType.RECORD_ACK,
            FrameType.LINK_PROBE_REPLY,
        )
    )
    b.runtime.send_record(next(iter(b.runtime.sessions)), 1, b"from B")
    sim.run(until_ms=sim.now_ms + 60_000)
    assert a.runtime.presence.last_exchanged(B) == set_up  # heard B, but no answer
    assert a.runtime.presence.last_heard(B) > set_up
    a.port.drop_rx = None
    a.runtime.send_record(key, 1, b"from A")
    sim.run(until_ms=sim.now_ms + 60_000)
    assert a.runtime.presence.last_exchanged(B) > set_up  # B's RECORD_ACK answered


def test_adapter_health_reaches_the_transmit_controller() -> None:
    # Decision 0071: the station's port passes RESTARTING and FAILED on as an
    # adapter fault, READY clears it, DEGRADED keeps working and names what is
    # reduced, and only the defined capabilities can be named.
    import pytest

    from pyrsos.link_api import Health, HealthEvent

    sim = Simulation(92)
    a = runtime_station(sim, cfg(A))
    a.runtime.start()
    sim.run(until_ms=5_000)  # whatever the adapter says while it starts
    port = a.port
    port.on_event(HealthEvent(Health.DEGRADED, degraded=("snr_reporting", "busy_detection")))
    assert port.degraded == ("snr_reporting", "busy_detection")
    assert port.controller.adapter_down is None  # still transmitting
    port.on_event(HealthEvent(Health.FAILED))
    assert port.controller.adapter_down == "failed"
    port.on_event(HealthEvent(Health.READY, at_ms=a.runtime.now()))
    assert port.controller.adapter_down is None and port.degraded == ()
    with pytest.raises(ValueError):
        HealthEvent(Health.DEGRADED, degraded=("mood",))
    with pytest.raises(ValueError):
        HealthEvent(Health.READY, degraded=("snr_reporting",))


def _transmissions(station: RuntimeStation) -> list[tuple[str, bool, str]]:
    """Records every frame the station hands to its radio: (type, robust, phase)."""
    from pyrsos.codec import DecodeContext, decode_envelope
    from pyrsos.codec.registry import FrameType

    sent: list[tuple[str, bool, str]] = []
    original = station.port.transmit
    ctx = DecodeContext(256, 128)

    def watched(frames: tuple[bytes, ...], robust: bool) -> tuple[str, int | None] | None:
        phases = {s.state.phase.value for s in station.runtime.sessions.values()}
        for frame in frames:
            kind = FrameType(decode_envelope(frame, ctx).header.type).name
            sent.append((kind, robust, ",".join(sorted(phases))))
        return original(frames, robust)

    station.port.transmit = watched  # type: ignore[method-assign]
    return sent


SESSION_ONLY = {"RECORD_SINGLE", "RECORD_FRAGMENT", "RECORD_ACK", "DATAGRAM", "LINK_PROBE"}


def test_a_recovering_session_sends_none_of_its_frames() -> None:
    # Spec 8.3, decision 0071: in LINK_RECOVERY the initiator stops new records and
    # datagrams and the responder sends no data; their frames wait, kept, and only
    # RESUME and RESUME_ACK go out. After the resume the robust fallback ends with
    # the peer's first answer, and the held data is delivered.
    from pyrsos.transport.runtime import Answer

    sim = Simulation(93)
    a, b = runtime_station(sim, cfg(A)), runtime_station(sim, cfg(B))
    for station in (a, b):
        station.runtime.register_application(IM.app, lambda r: Answer(True))
    a.runtime.start()
    b.runtime.start()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    b_key = next(iter(b.runtime.sessions))
    sent_a, sent_b = _transmissions(a), _transmissions(b)
    cut = True
    a.port.drop_rx = lambda f: cut  # the link is lost both ways
    b.port.drop_rx = lambda f: cut
    for _ in range(90):  # until A has started recovering
        sim.run(until_ms=sim.now_ms + 5_000)
        if a.runtime.sessions[key].state.phase.value == "link_recovery":
            break
    assert a.runtime.sessions[key].state.phase.value == "link_recovery"
    a.runtime.send_record(key, 1, b"held at A " * 40)  # new data during recovery
    a.runtime.send_datagram(key, 1, b"dgram")
    b.runtime.send_record(b_key, 1, b"held at B")
    sim.run(until_ms=sim.now_ms + 20_000)
    during_a = [k for k, _, ph in sent_a if "link_recovery" in ph]
    during_b = [k for k, _, ph in sent_b if "link_recovery" in ph]
    assert "RESUME" in during_a and not SESSION_ONLY & set(during_a)
    assert not SESSION_ONLY & set(during_b)  # the passive responder is silent
    cut = False  # the link comes back
    sim.run(until_ms=sim.now_ms + 120_000)
    assert a.runtime.sessions[key].state.phase.value == "connected"
    after = [(k, r) for k, r, ph in sent_a if "link_recovery" not in ph][-30:]
    assert any(k.startswith("RECORD") for k, _ in after)  # the held data went
    assert key not in a.runtime._robust_sessions  # answered: back to the link's mode
    results = [r[2] for r in a.runtime.record_results if r[1] == key]
    assert [getattr(r, "outcome", None) and r.outcome.value for r in results] == ["accepted"]


def test_close_works_in_every_phase() -> None:
    # Decision 0071: Close on a pending call declines it; on an answered but
    # unconfirmed session it starts the DISCONNECT exchange; in recovery it
    # abandons recovery; repeated, it changes nothing.
    sim, a, b = pair(b_auto=False)
    sim.run(until_ms=130_000)
    key = a.runtime.connect(B, (IM.app,))
    sim.run(until_ms=sim.now_ms + 10_000)
    (pending,) = b.runtime.sessions.values()
    assert pending.state.phase is Phase.REQUEST_RECEIVED
    b.runtime.disconnect(pending.key)
    assert pending.state.phase is Phase.CLOSED
    sim.run(until_ms=sim.now_ms + 30_000)
    assert a.runtime.sessions[key].state.phase is Phase.CLOSED  # declined, and told
    assert "rejected" in kinds(a)

    sim, a, b = pair()
    sim.run(until_ms=130_000)
    b.port.drop_rx = lambda f: (
        b.runtime.sessions
        and all(  # type: ignore[assignment]
            s.state.phase is Phase.ACCEPTED for s in b.runtime.sessions.values()
        )
    )
    a.runtime.connect(B, (IM.app,))
    for _ in range(40):
        sim.run(until_ms=sim.now_ms + 500)
        if any(s.state.phase is Phase.ACCEPTED for s in b.runtime.sessions.values()):
            break
    (accepted,) = b.runtime.sessions.values()
    assert accepted.state.phase is Phase.ACCEPTED
    b.runtime.disconnect(accepted.key)
    assert accepted.state.phase is Phase.DISCONNECTING
    b.runtime.disconnect(accepted.key)  # again: nothing more happens
    assert accepted.state.phase is Phase.DISCONNECTING

    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    a.port.drop_rx = b.port.drop_rx = lambda f: True
    for _ in range(90):
        sim.run(until_ms=sim.now_ms + 5_000)
        if a.runtime.sessions[key].state.phase is Phase.LINK_RECOVERY:
            break
    a.runtime.disconnect(key)
    assert a.runtime.sessions[key].state.phase is Phase.CLOSED


def test_leaving_a_session_sends_nothing_and_reports_its_records() -> None:
    # Decision 0128. Where the station goes, a DISCONNECT or a last identification
    # reaches nobody.
    for leaver in (A, B):
        sim, a, b = pair()
        sim.run(until_ms=130_000)
        connected(sim, a, b)
        station = {A: a, B: b}[leaver]
        (session,) = station.runtime.sessions.values()
        while not station.runtime.channels_to(session.peer, IM.app):
            sim.run(until_ms=sim.now_ms + 1_000)
        assert station.runtime.send_record(session.key, 1, b"x" * 900) is not None
        while not station.controller.radio.keyed:
            sim.run(until_ms=sim.now_ms + 100)
        assert station.runtime.send_record(session.key, 1, b"y") is not None
        station.runtime.leave(session.key)
        assert session.state.phase is Phase.CLOSED and "left" in kinds(station)
        outcomes = [r.outcome for _, _, r in station.runtime.record_results]  # type: ignore[union-attr]
        assert outcomes[0] is Outcome.DELIVERY_UNKNOWN and len(outcomes) == 2  # both reported
        station.runtime.leave(session.key)  # again: nothing more happens
        while station.controller.radio.keyed:  # the burst on the air goes on
            sim.run(until_ms=sim.now_ms + 10)
        left_at = sim.now_ms
        other = {A: b, B: a}[leaver]
        while other.runtime.sessions and any(
            s.state.phase is not Phase.CLOSED for s in other.runtime.sessions.values()
        ):
            sim.run(until_ms=sim.now_ms + 5_000)
            assert sim.now_ms < left_at + 1_200_000  # the peer closes by its own timers
        # Nothing of the session; a RESUME that is heard is answered, as for any closed one.
        assert set(sent_types(sim, leaver, left_at)) <= {FrameType.RESUME_ACK}


def test_leaving_withdraws_a_call_and_an_incoming_one() -> None:
    sim, a, b = pair(b_auto=False)
    sim.run(until_ms=130_000)
    key = a.runtime.connect(B, (IM.app,))
    sim.run(until_ms=sim.now_ms + 10_000)
    (pending,) = b.runtime.sessions.values()
    assert pending.state.phase is Phase.REQUEST_RECEIVED
    a.runtime.leave(key)
    b.runtime.leave(pending.key)
    now = sim.now_ms
    assert a.runtime.sessions[key].state.phase is pending.state.phase is Phase.CLOSED
    sim.run(until_ms=now + 120_000)
    assert sent_types(sim, A, now) == sent_types(sim, B, now) == []


def test_a_peer_heard_closing_a_session_that_was_left_is_answered() -> None:
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    (peer,) = b.runtime.sessions.values()
    a.runtime.leave(key)
    now = sim.now_ms
    b.runtime.disconnect(peer.key)
    sim.run(until_ms=now + 20_000)
    assert sent_types(sim, A, now) == [FrameType.DISCONNECT_ACK]
    assert peer.state.phase is Phase.CLOSED


def test_a_closed_session_answers_resume_at_once() -> None:
    # Decision 0071, spec 8.3: a station that no longer holds a session answers
    # RESUME with status 1, also while the closed session lingers to answer
    # duplicate DISCONNECTs; the peer then closes at once.
    from pyrsos.codec.registry import FrameType

    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    b_key = next(iter(b.runtime.sessions))
    a.port.drop_rx = b.port.drop_rx = lambda f: True  # the link is lost
    for _ in range(90):
        sim.run(until_ms=sim.now_ms + 5_000)
        if a.runtime.sessions[key].state.phase is Phase.LINK_RECOVERY:
            break
    assert a.runtime.sessions[key].state.phase is Phase.LINK_RECOVERY
    b.runtime.disconnect(b_key)  # B's operator closes; A cannot hear it
    for _ in range(120):
        sim.run(until_ms=sim.now_ms + 1_000)
        if b.runtime.sessions[b_key].state.phase is Phase.CLOSED:
            break
    assert b.runtime.sessions[b_key].state.phase is Phase.CLOSED  # and lingering
    assert a.runtime.sessions[key].state.phase is Phase.LINK_RECOVERY  # still trying
    sim.run(until_ms=sim.now_ms + 15_000)  # B's last frames go out unheard
    back = sim.now_ms
    a.port.drop_rx = b.port.drop_rx = None  # the link returns within the linger
    sim.run(until_ms=sim.now_ms + 40_000)
    assert FrameType.RESUME_ACK in sent_types(sim, B, back)
    assert a.runtime.sessions[key].state.phase is Phase.CLOSED


def test_a_request_id_stays_reserved_while_its_session_lives() -> None:
    # Decision 0075: the peer routes a request to any transaction it holds with
    # that ID, open or lingering; so the ID is reserved for the session's whole
    # life and 240 s after its close, not just 240 s after it was drawn.
    from pyrsos.transport.runtime import REQUEST_ID_REUSE_MS

    def drawn(station: RuntimeStation, *values: int) -> int:
        """What _new_request_id picks when the random draws are ``values``."""
        draws = iter(values)
        real = station.runtime.rng.randint
        station.runtime.rng.randint = lambda lo, hi: next(draws)  # type: ignore[method-assign]
        try:
            return station.runtime._new_request_id(B)
        finally:
            station.runtime.rng.randint = real  # type: ignore[method-assign]

    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    rid = a.runtime.sessions[key].state.request.request_id  # type: ignore[union-attr]
    other = rid + 1 if rid < 0xFFFF else 1
    sim.run(until_ms=sim.now_ms + 2 * REQUEST_ID_REUSE_MS)  # a long session
    assert a.runtime.sessions[key].state.phase is Phase.CONNECTED
    assert drawn(a, rid, other) == other  # still reserved: the session lives
    a.runtime.disconnect(key)
    sim.run(until_ms=sim.now_ms + 30_000)
    assert a.runtime.sessions[key].state.phase is Phase.CLOSED
    assert drawn(a, rid, other) == other  # reserved after the close too
    sim.run(until_ms=sim.now_ms + REQUEST_ID_REUSE_MS)
    assert drawn(a, rid) == rid  # free at last


def test_a_record_never_reaches_the_radio_after_its_expiry() -> None:
    # Decision 0072: however long a record's frames wait in the queue (here behind
    # a busy channel), none goes out at or after the record's expiry.
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    sent = _transmissions(a)
    a.runtime.channel_busy(True, a.runtime.now())  # busy past the deadline
    a.runtime.send_record(key, 1, b"late " * 30, expires_in_ms=5_000)
    deadline = a.runtime.now() + 5_000
    sim.run(until_ms=sim.now_ms + 20_000)
    a.runtime.channel_busy(False, a.runtime.now())
    sim.run(until_ms=sim.now_ms + 20_000)
    data = {"RECORD_SINGLE", "RECORD_FRAGMENT"}
    assert not [k for k, _, _ in sent if k in data]  # none of its data went out
    assert a.runtime.now() > deadline
    results = [r[2] for r in a.runtime.record_results if r[1] == key]
    assert results and results[0].outcome.value != "accepted"


def test_the_queue_never_picks_a_frame_past_its_deadline() -> None:
    # Decision 0072: the deadline is checked at the moment a frame would go to the
    # radio, so even a pick at the very instant of expiry, before the expiry timer
    # has withdrawn the record, cannot send it.
    from pyrsos.transport.scheduler import Queued

    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    sim.run(until_ms=sim.now_ms + 30_000)  # quiet: nothing else queued
    now = a.runtime.now()
    a.runtime.send_record(key, 1, b"x")
    entry = next(e for e in a.runtime._tx._entries if e.key == key)
    a.runtime._tx._entries[:] = [
        e._replace(not_after_ms=now) if e is entry else e for e in a.runtime._tx._entries
    ]
    assert a.runtime._next_allowed() is None  # at its deadline: never picked
    a.runtime._tx._entries[:] = [
        e._replace(not_after_ms=now + 1) if e.key == key else e for e in a.runtime._tx._entries
    ]
    assert a.runtime._next_allowed() is not None  # before it: picked
    assert isinstance(entry, Queued)


def test_a_closing_peers_identification_does_not_end_recovery() -> None:
    # Decision 0073, spec 8.3: B closes while the link is down and its final
    # CALLSIGN_ID is the first frame A hears when the link returns. A must not
    # resume on it; its RESUME then learns at once that the session is gone.
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    b_key = next(iter(b.runtime.sessions))
    a.port.drop_rx = b.port.drop_rx = lambda f: True
    for _ in range(90):
        sim.run(until_ms=sim.now_ms + 5_000)
        if a.runtime.sessions[key].state.phase is Phase.LINK_RECOVERY:
            break
    b.runtime.disconnect(b_key)
    for _ in range(120):
        sim.run(until_ms=sim.now_ms + 1_000)
        if b.runtime.sessions[b_key].state.phase is Phase.CLOSED:
            break
    assert a.runtime.sessions[key].state.phase is Phase.LINK_RECOVERY
    a.port.drop_rx = b.port.drop_rx = None  # back at once: B's last frames are heard
    phases = []
    for _ in range(90):
        sim.run(until_ms=sim.now_ms + 1_000)
        phases.append(a.runtime.sessions[key].state.phase)
    assert Phase.CONNECTED not in phases  # never resumed on the identification
    assert phases[-1] is Phase.CLOSED


def test_a_disconnect_during_recovery_closes() -> None:
    # Decision 0073, spec 8.5 before 8.3: a DISCONNECT heard while recovering is
    # answered and closes the session, on either side.
    from pyrsos.codec.registry import FrameType

    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    b_key = next(iter(b.runtime.sessions))
    a.port.drop_rx = lambda f: True  # only A loses the link
    for _ in range(90):
        sim.run(until_ms=sim.now_ms + 5_000)
        if a.runtime.sessions[key].state.phase is Phase.LINK_RECOVERY:
            break
    assert a.runtime.sessions[key].state.phase is Phase.LINK_RECOVERY
    a.port.drop_rx = None
    b.runtime.disconnect(b_key)  # B, still connected, closes
    since = sim.now_ms
    sim.run(until_ms=sim.now_ms + 30_000)
    assert a.runtime.sessions[key].state.phase is Phase.CLOSED
    assert FrameType.DISCONNECT_ACK in sent_types(sim, A, since)


def _two_channels() -> tuple[Simulation, RuntimeStation, RuntimeStation, int]:
    from pyrsos.transport.runtime import Answer

    files = ProfileRef(0x0100, 1)
    apps = (IM, AppSupport(files))

    def station_cfg(call: str) -> RuntimeConfig:
        station = StationConfig(call, (SIM,), Capability.DATAGRAM, 100_000, 64)
        return RuntimeConfig(station, apps, auto_accept=True)

    sim = Simulation(35)
    a = runtime_station(sim, station_cfg(A), duty_fraction=1.0)
    b = runtime_station(sim, station_cfg(B), duty_fraction=1.0)
    a.runtime.start()
    b.runtime.start()
    sim.run(until_ms=130_000)
    key = a.runtime.connect(B, (IM.app, files))
    sim.run(until_ms=sim.now_ms + 60_000)
    for app in (IM.app, files):
        b.runtime.register_application(app, lambda r: Answer(True))
    assert a.runtime.sessions[key].channels.open_numbers() == [1, 2]  # type: ignore[union-attr]
    return sim, a, b, key


def _close(station: RuntimeStation, key: int, number: int) -> None:
    from pyrsos.state import CloseChannel

    station.runtime._post(("channels", key), CloseChannel(number))
    station.runtime._drain()


def test_closing_a_channel_takes_back_its_queued_frames_only() -> None:
    # Decision 0074 (findings 59, 61, 63): record data, datagrams and the channel's
    # ACK entries still queued go; channel 2's stay; an ACK keeps its other entries.
    from pyrsos.codec import Frame
    from pyrsos.codec.frames import AckReceived, RecordAck
    from pyrsos.state import Outcome, RecordDone

    sim, a, b, key = _two_channels()
    a.runtime.channel_busy(True, a.runtime.now())  # everything waits in the queue
    for number in (1, 2):
        a.runtime.send_record(key, number, b"r" * 40)
        a.runtime.send_datagram(key, number, b"d")
    sid = a.runtime.sessions[key].session_id
    assert sid is not None
    header = SessionHeader(FrameType.RECORD_ACK, sid, 0, False, False)
    mixed = Frame(header, RecordAck(64, (AckReceived(1, 7), AckReceived(2, 8))))
    a.runtime._enqueue(("receiver", key), mixed)
    _close(a, key, 1)
    left = [e.frame.body for e in a.runtime._tx if e.key == key]
    # Only the CLOSE itself is left for channel 1: it still has to go out.
    ch1 = [type(x).__name__ for x in left if getattr(x, "channel", None) == 1]
    assert ch1 == ["ChannelClose"]
    assert {type(x).__name__ for x in left if getattr(x, "channel", None) == 2} >= {
        "RecordSingle",
        "Datagram",
    }
    (ack,) = [x for x in left if isinstance(x, RecordAck)]
    assert ack.entries == (AckReceived(2, 8),)
    done = [r[2] for r in a.runtime.record_results if r[1] == key]
    assert done == [RecordDone(1, 0, Outcome.REJECTED, 0x03)]  # all taken back: never left


def test_a_fragment_with_the_modem_at_the_close_is_delivery_unknown() -> None:
    # The boundary that decides the outcome: a part handed to the modem, its
    # outcome not known, when the channel closes. It may have left.
    from pyrsos.state import Outcome, RecordDone

    sim, a, b, key = _two_channels()
    a.runtime.send_record(key, 1, b"q" * 40)
    for _ in range(400):
        sim.run(until_ms=sim.now_ms + 50)
        if a.runtime._transmitting:
            break
    assert a.runtime._transmitting  # with the modem now
    _close(a, key, 1)
    done = [r[2] for r in a.runtime.record_results if r[1] == key]
    assert done == [RecordDone(1, 0, Outcome.DELIVERY_UNKNOWN)]


def test_a_repeated_record_frame_reaches_the_receiver_and_is_answered() -> None:
    # Finding 13, decision 0076: the anti-replay window classifies an exact repeat
    # as a duplicate; the runtime gives it to the receiver too, which answers with
    # a RECORD_ACK instead of staying silent.
    from pyrsos.codec.registry import FrameType
    from pyrsos.transport.runtime import Answer

    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    b.runtime.register_application(IM.app, lambda r: Answer(True))
    record_frames: list[bytes] = []
    original = a.port.transmit

    def keep(frames: tuple[bytes, ...], robust: bool) -> tuple[str, int | None] | None:
        for frame in frames:
            if decode_envelope(frame, CTX).header.type == FrameType.RECORD_SINGLE:
                record_frames.append(frame)
        return original(frames, robust)

    a.port.transmit = keep  # type: ignore[method-assign]
    a.runtime.send_record(key, 1, b"once")
    sim.run(until_ms=sim.now_ms + 30_000)
    assert record_frames and len(b.runtime.received_records) == 1
    since = sim.now_ms
    b.runtime.receive(record_frames[0])  # the same bytes again: a link-layer repeat
    sim.run(until_ms=sim.now_ms + 20_000)
    assert len(b.runtime.received_records) == 1  # never delivered twice
    assert FrameType.RECORD_ACK in sent_types(sim, B, since)  # and answered


def test_a_lost_link_quality_starts_recovery_and_holds_data() -> None:
    # Finding 39, spec 11.6: on Lost all data waits and every connected session
    # enters recovery (8.3), as a lost link makes it.
    from pyrsos.transport.scheduler import Quality

    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    sent = _transmissions(a)
    a.runtime.set_link_quality(Quality.LOST)
    assert a.runtime.sessions[key].state.phase is Phase.LINK_RECOVERY
    a.runtime.send_record(key, 1, b"waits")
    sim.run(until_ms=sim.now_ms + 20_000)
    assert not [k for k, _, _ in sent if k in ("RECORD_SINGLE", "RECORD_FRAGMENT")]


def test_a_late_delivered_frame_is_dated_by_its_arrival() -> None:
    # Finding 37, decision 0078: the adapter's arrival time dates presence and the
    # link report, so a frame delivered late never looks fresher than it is.
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    held: list[bytes] = []
    a.port.drop_rx = lambda f: not held and not held.append(f)  # keep B's next frame
    a.runtime.send_record(key, 1, b"ping")
    sim.run(until_ms=sim.now_ms + 20_000)
    a.port.drop_rx = None
    assert held
    arrived = a.runtime.now() - 7_000
    a.runtime.receive(held[0], -3.0, 2, arrived)  # handed over 7 s late
    report = a.runtime.link_report(B)
    assert report is not None and report[0] == arrived and report[1] == -3.0


def test_adapter_metrics_drive_quality_and_reach_the_gateway() -> None:
    # Finding 38, decision 0078: a Metrics report's quality class drives the
    # scheduler, and the whole report reaches the gateway's listener.
    from pyrsos.link_api import Metrics
    from pyrsos.transport.scheduler import Quality

    sim, a, b = pair()
    sim.run(until_ms=130_000)
    seen: list[tuple[Metrics, int]] = []
    a.port.on_metrics = lambda m, age: seen.append((m, age))
    measured_at = a.adapter.clock.monotonic_ms() - 1_500  # reported 1.5 s late
    report = Metrics(measured_at, -12.0, 5, 2, 1, 300.0, "poor", False, 2_400, 0.08, 3)
    a.port.on_event(report)
    assert a.runtime._tx.quality is Quality.POOR and seen == [(report, 1_500)]


def test_link_metrics_events_carry_every_field_and_the_age() -> None:
    # Spec 11.6, decision 0081: bandwidth, frame error estimate, link
    # retransmissions and the measurement's age reach the event stream.
    from pyrsos.gateway.events import EventBus
    from pyrsos.link_api import Metrics

    bus = EventBus()
    got: list[dict[str, object]] = []
    real = bus.publish

    def keep(kind: str, data: dict[str, object]) -> object:
        got.append(data)
        return real(kind, data)

    bus.publish = keep  # type: ignore[method-assign, assignment]
    bus.adapter_metrics(Metrics(0, -3.0, 9, 1, 4, 900.0, "good", True, 2_400, 0.02, 1), 250)
    (data,) = got
    assert data["age_ms"] == 250 and data["bandwidth_hz"] == 2_400
    assert data["frame_error_rate"] == 0.02 and data["link_retransmissions"] == 1


def test_repeated_lost_assessments_do_not_restart_recovery() -> None:
    # Decision 0077: recovery follows the transition into Lost,
    # not every repeated observation of it.
    from pyrsos.transport.scheduler import Quality

    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    a.runtime.set_link_quality(Quality.LOST)
    session = a.runtime.sessions[key]
    first = session.state
    sim.run(until_ms=sim.now_ms + 1_000)
    during = session.state
    for _ in range(5):
        a.runtime.set_link_quality(Quality.LOST)
    assert session.state == during and during.phase is Phase.LINK_RECOVERY
    assert first.phase is Phase.LINK_RECOVERY


def _job_outcomes(station: RuntimeStation) -> list[bool]:
    """Records what the port tells the runtime when each job ends."""
    outcomes: list[bool] = []
    original = station.runtime.transmitted

    def record(sent: bool, air_ms: int = 0) -> None:
        outcomes.append(sent)
        original(sent, air_ms)

    station.runtime.transmitted = record  # type: ignore[method-assign]
    return outcomes


def test_a_refused_submission_releases_its_grant() -> None:
    # Finding 32, decision 0079: QueueFull after keying would leave PTT keyed with
    # no event ever to end it; the grant is released at once instead.
    from pyrsos.link_api import QueueFull

    sim, a, b = pair()
    sim.run(until_ms=130_000)
    real = a.adapter.submit

    async def full(job: object) -> int:
        raise QueueFull()

    a.adapter.submit = full  # type: ignore[method-assign]
    assert a.port.transmit((b"\x01x",), True) == ("adapter_refused", None)
    assert not a.controller.radio.keyed and a.controller._grant is None
    a.adapter.submit = real  # type: ignore[method-assign]
    assert a.port.transmit((b"\x01x",), True) is None  # the next one goes


def test_what_counts_as_sent_when_a_job_ends() -> None:
    # Findings 45, 46, decision 0079: a burst completed on the air counts as sent
    # even if the job fails after it; one the watchdog cut never does, whatever
    # the adapter reports afterwards.
    from pyrsos.link_api import JobEvent, JobState

    sim, a, b = pair()
    sim.run(until_ms=130_000)
    outcomes = _job_outcomes(a)
    a.adapter.listener = None  # events are given by hand below

    def end(*states: JobState) -> None:
        assert a.port.transmit((b"\x01x",), True) is None
        job = a.port._job
        assert job is not None
        for state in states:
            a.port.on_event(JobEvent(job, state, a.runtime.now()))

    end(JobState.TX_COMPLETED, JobState.FAILED)
    assert outcomes[-1] is True  # on the air before it failed
    end(JobState.FAILED)
    assert outcomes[-1] is False
    assert a.port.transmit((b"\x01x",), True) is None
    grant = a.port._grant
    assert grant is not None
    a.controller._watchdog(grant)  # cut before the adapter says anything
    a.port.on_event(JobEvent(a.port._job or 0, JobState.COMPLETED, a.runtime.now()))
    assert outcomes[-1] is False and not a.controller.radio.keyed
    # Both orders of a cut and the burst completing: the burst completed on the air
    # before the cut stays sent; one that completes only after the cut does not.
    assert a.port.transmit((b"\x01x",), True) is None
    job, grant = a.port._job or 0, a.port._grant
    assert grant is not None
    a.port.on_event(JobEvent(job, JobState.TX_COMPLETED, a.runtime.now()))
    a.controller._watchdog(grant)
    a.port.on_event(JobEvent(job, JobState.COMPLETED, a.runtime.now()))
    assert outcomes[-1] is True
    assert a.port.transmit((b"\x01x",), True) is None
    job, grant = a.port._job or 0, a.port._grant
    assert grant is not None
    a.controller._watchdog(grant)
    a.port.on_event(JobEvent(job, JobState.TX_COMPLETED, a.runtime.now()))
    a.port.on_event(JobEvent(job, JobState.COMPLETED, a.runtime.now()))
    assert outcomes[-1] is False


def test_nothing_is_keyed_before_the_adapter_is_ready() -> None:
    # Finding 44, decision 0079: the controller starts with the adapter not ready;
    # an assembled station is ready once its adapter has spoken. The simulated modem
    # speaks at once, the real one when it has listened.
    sim, a, b = pair()
    if on_the_modem():
        assert a.controller.adapter_down == "not_ready"
        assert a.port.transmit((b"too early",), True) == ("adapter_unavailable", None)
        sim.run(until_ms=5_000)
    assert a.controller.adapter_down is None


def test_without_a_lasting_history_no_session_is_opened_or_accepted() -> None:
    # Finding 55, decision 0080, spec 4.2: a runtime built without a history it can
    # keep across restarts waits out the horizon, as initiator and as responder.
    import pytest

    from pyrsos.transport.halves import HALF_REUSE_HORIZON_MS, HalfHistory
    from pyrsos.transport.runtime import SessionsUnavailable, StationRuntime

    sim, a, b = pair()
    sim.run(until_ms=130_000)
    bare = StationRuntime(a.runtime.cfg, a.runtime.clock, sim, a.port, a.runtime.rng)
    assert bare.halves.blocked()  # the default history cannot outlive this run
    with pytest.raises(SessionsUnavailable):
        bare.connect(B, (IM.app,))
    clock = b.runtime.clock
    b.runtime.halves = HalfHistory(clock.monotonic_ms, clock.utc_s)  # no store
    key = a.runtime.connect(B, (IM.app,))
    sim.run(until_ms=sim.now_ms + 60_000)
    assert a.runtime.sessions[key].state.phase is Phase.CLOSED  # refused, not accepted
    assert all(s.state.phase is Phase.CLOSED for s in b.runtime.sessions.values())
    first = HalfHistory(clock.monotonic_ms, clock.utc_s, first_run=True)
    assert not first.blocked()  # only a station with no earlier life may skip it
    assert b.runtime.halves.blocked_for_s() <= HALF_REUSE_HORIZON_MS // 1000


def test_a_closed_session_acknowledges_no_record_while_it_lingers() -> None:
    """Regression (decision 0105): A's link fails and its recovery budget closes
    the session while B still sends. Records B sends into A's 120 s of linger
    reach A, which answers only a DISCONNECT then: no RECORD_ACK, since no data
    goes out after CLOSED (spec 14.3 invariant 7)."""
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    sid = a.runtime.sessions[key].session_id
    a.port.drop_rx = lambda data: True  # A hears nothing: its link is lost
    while "unconfirmed_records" not in kinds(a):
        assert sim.now_ms < 1_200_000
        sim.run(until_ms=sim.now_ms + 5_000)
    closed_at = next(t for t, _, n in a.runtime.notes if n.kind == "unconfirmed_records")
    assert sim.now_ms - closed_at < CLOSED_LINGER_MS  # A still lingers
    a.port.drop_rx = None
    b_session = b.runtime.session_for(sid or 0)
    assert b_session is not None and b_session.state.phase is Phase.CONNECTED
    channel = b_session.channels.open_numbers()[0]  # type: ignore[union-attr]
    assert b.runtime.send_record(b_session.key, channel, b"into the linger") is not None
    sim.run(until_ms=sim.now_ms + 30_000)
    heard = [r for r in sim.capture.records if r["station"] == A and r["dir"] == "rx"]
    assert any(r["t"] > closed_at for r in heard)  # B's record reached A
    late = [
        decode_envelope(bytes.fromhex(r["frame"]), CTX).header
        for r in sim.capture.records
        if r["station"] == A and r["dir"] == "tx" and r["t"] > closed_at
    ]
    ours = [h.type for h in late if isinstance(h, SessionHeader) and h.session_id == sid]
    assert FrameType.RECORD_ACK not in ours


def test_the_stations_keep_to_the_frame_sizes_of_their_adapter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Spec 11.1: the profile declares the session MTU and the discovery maximum.
    # With an adapter below the simulator's 256 bytes, a long record has to be cut
    # into smaller frames; the station must not go by limits of its own.
    monkeypatch.setattr(sim_profile, "MTU", 124)
    monkeypatch.setattr(sim_profile, "DISCOVERY_MAX", 124)
    monkeypatch.setattr("pyrsos.adapters.sim.burst.MTU", 124)
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    context = a.runtime.cfg.context
    assert (context.mtu, context.discovery_max) == (124, 124)
    record = bytes(range(256)) * 2
    assert a.runtime.send_record(key, 1, record) is not None
    sim.run(until_ms=sim.now_ms + 300_000)
    assert [r.data for _, _, r in b.runtime.received_records] == [record]
    longest = max(len(r["frame"]) // 2 for r in sim.capture.records if r["dir"] == "tx")
    assert longest == 124


def test_a_probe_that_waits_for_the_radio_does_not_lose_the_link() -> None:
    # Decision 0120: the radio holds A's keepalive probe back for 50 s, longer than three
    # waits for a reply. The link is good, and the probe is answered once it goes out.
    sim, a, b = pair()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    sim.run(until_ms=sim.now_ms + 20_000)
    transmit, held = a.port.transmit, {"until": 0}

    def holding(frames: tuple[bytes, ...], robust: bool) -> tuple[str, int | None] | None:
        if not held["until"]:
            held["until"] = sim.now_ms + 50_000
        if sim.now_ms < held["until"]:
            return "duty_cycle", held["until"]
        return transmit(frames, robust)

    a.port.transmit = holding  # type: ignore[method-assign]
    sim.run(until_ms=sim.now_ms + 420_000)
    assert held["until"] and sim.now_ms > held["until"] + 30_000
    assert a.runtime.sessions[key].state.phase is Phase.CONNECTED
    assert "link_lost" not in kinds(a)
    assert a.runtime.sessions[key].state.probes_unanswered == 0  # it was answered


def test_how_a_call_goes_that_nobody_answers() -> None:
    # Decision 0140: the operator sees each try, and when the next one is due.
    sim, a, _ = pair()
    sim.run(until_ms=130_000)
    key = a.runtime.connect("QK1A", (IM.app,))
    assert a.runtime.calling(key) is not None
    seen: dict[int, list[int]] = {}
    while (progress := a.runtime.calling(key)) is not None:
        assert progress.attempts == 5
        seen.setdefault(progress.attempt, []).append(progress.left_ms)
        sim.run(until_ms=sim.now_ms + 1_000)
    assert list(seen) == [1, 2, 3, 4, 5]
    for left in seen.values():  # it counts down, second by second, and to its end
        assert left[0] >= 14_000 and left[-1] <= 1_000
        assert {before - after for before, after in zip(left, left[1:], strict=False)} == {1_000}
    assert kinds(a)[-1] == "failed" and a.runtime.calling(999) is None


def test_a_call_that_waits_for_the_channel_says_so() -> None:
    sim, a, _ = pair()
    sim.run(until_ms=130_000)
    a.runtime.channel_busy(True, a.runtime.now())
    key = a.runtime.connect("QK1A", (IM.app,))
    progress = a.runtime.calling(key)
    assert progress is not None and progress.waits and progress.attempt == 1
