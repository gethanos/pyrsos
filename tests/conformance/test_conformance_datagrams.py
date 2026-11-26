# SPDX-License-Identifier: AGPL-3.0-or-later
"""Datagram conformance: spec 7.8, 14.4 D01 (T4.7)."""

import pytest

from pyrsos.codec import (
    DecodeContext,
    Frame,
    ProfileRef,
    SessionHeader,
    decode_envelope,
    encode_frame,
)
from pyrsos.codec.frames import Datagram
from pyrsos.codec.registry import Capability, FrameType
from pyrsos.sim import Simulation
from pyrsos.state import AppSupport, StationConfig
from pyrsos.transport.runtime import ReceivedDatagram, RuntimeConfig
from tests.sim.test_runtime_in_simulation import SIM, A, B, connected
from tests.sim_runtime import runtime_station

CTX = DecodeContext(256, 128)
IM = AppSupport(ProfileRef(0x0001, 1))


def stations(
    caps_a: Capability, caps_b: Capability, seed: int
) -> tuple[Simulation, object, object]:
    sim = Simulation(seed)
    a = runtime_station(sim, RuntimeConfig(StationConfig(A, (SIM,), caps_a, 4096, 64), (IM,)))
    b = runtime_station(
        sim, RuntimeConfig(StationConfig(B, (SIM,), caps_b, 4096, 64), (IM,), auto_accept=True)
    )
    a.runtime.start()
    b.runtime.start()
    sim.run(until_ms=130_000)
    return sim, a, b


def datagrams_sent(sim: Simulation, station: str) -> int:
    return sum(
        1
        for r in sim.capture.records
        if r["station"] == station
        and r["dir"] == "tx"
        and decode_envelope(bytes.fromhex(r["frame"]), CTX).header.type is FrameType.DATAGRAM
    )


@pytest.mark.conformance("D01")
def test_D01_datagram_without_the_capability_is_not_sent_or_is_discarded() -> None:
    # B does not offer DATAGRAM, so the session lacks capability bit 1.
    sim, a, b = stations(Capability.DATAGRAM, Capability(0), seed=41)
    key = connected(sim, a, b)  # type: ignore[arg-type]
    assert not a.runtime.send_datagram(key, 1, b"not sent")  # type: ignore[attr-defined]
    sim.run(until_ms=sim.now_ms + 10_000)
    assert datagrams_sent(sim, A) == 0
    # A datagram arriving anyway, here written by the test, is discarded.
    sid = a.runtime.sessions[key].session_id or 0  # type: ignore[attr-defined]
    peer = b.runtime.session_for(sid)  # type: ignore[attr-defined]
    assert peer is not None
    seq = (peer.window.highest or 0) + 1
    frame = Frame(
        SessionHeader(FrameType.DATAGRAM, sid, seq, False, False), Datagram(1, b"discarded")
    )
    b.runtime.receive(encode_frame(frame))  # type: ignore[attr-defined]
    assert b.runtime.received_datagrams == []  # type: ignore[attr-defined]


def test_datagrams_with_the_capability_arrive_once_and_are_never_acknowledged() -> None:
    sim, a, b = stations(Capability.DATAGRAM, Capability.DATAGRAM, seed=42)
    key = connected(sim, a, b)  # type: ignore[arg-type]
    heard: list[ReceivedDatagram] = []
    b.runtime.register_datagram_handler(IM.app, heard.append)  # type: ignore[attr-defined]
    acks_before = [r for r in sim.capture.records if r["station"] == B and r["dir"] == "tx"]
    assert a.runtime.send_datagram(key, 1, b"CQ CQ")  # type: ignore[attr-defined]
    sim.run(until_ms=sim.now_ms + 30_000)
    assert [(d.channel, d.payload, d.peer) for d in heard] == [(1, b"CQ CQ", A)]
    assert datagrams_sent(sim, A) == 1  # sent once
    record_acks = [
        r
        for r in sim.capture.records[len(acks_before) :]
        if r["station"] == B
        and r["dir"] == "tx"
        and decode_envelope(bytes.fromhex(r["frame"]), CTX).header.type is FrameType.RECORD_ACK
    ]
    assert record_acks == []  # no transport acknowledgement
