# SPDX-License-Identifier: AGPL-3.0-or-later
"""A burst the port took and could not key after all (decision 0122):
``StationRuntime.not_keyed``, the refusal of ``RadioPort.transmit`` come late."""

from collections.abc import Callable

from pyrsos.codec import decode_envelope
from pyrsos.codec.registry import FrameType
from pyrsos.sim import Simulation
from pyrsos.state import CloseChannel, Outcome, RecordDone
from pyrsos.transport.runtime import Answer
from tests.scenarios import CTX
from tests.sim.test_runtime_in_simulation import IM, A, B, cfg, connected, kinds
from tests.sim_runtime import RuntimeStation, runtime_station

CHECK_MS = 200  # the radio is asked something before it is keyed


class Unkeyed:
    """Between a station and its port: takes chosen bursts and does not key them."""

    def __init__(self, sim: Simulation, station: RuntimeStation) -> None:
        self.sim, self.station = sim, station
        self.transmit = station.port.transmit
        self.taken: list[tuple[bytes, ...]] = []  # every burst not keyed
        self.keyed: list[tuple[bytes, ...]] = []
        self.wanted: Callable[[tuple[bytes, ...]], bool] = lambda frames: False
        self.meanwhile: Callable[[], None] = lambda: None
        station.port.transmit = self.take  # type: ignore[method-assign]

    def take(self, frames: tuple[bytes, ...], robust: bool) -> tuple[str, int | None] | None:
        if not self.wanted(frames):
            refused = self.transmit(frames, robust)
            if refused is None:
                self.keyed.append(frames)
            return refused
        self.taken.append(frames)
        self.sim.schedule(self.sim.now_ms + CHECK_MS, self.give_back)
        return None

    def give_back(self) -> None:
        self.meanwhile()
        self.station.runtime.not_keyed("channel_busy")


def types(frames: tuple[bytes, ...]) -> list[FrameType]:
    return [FrameType(decode_envelope(f, CTX).header.type) for f in frames]


def carries(ftype: FrameType) -> Callable[[tuple[bytes, ...]], bool]:
    return lambda frames: ftype in types(frames)


def stations() -> tuple[Simulation, RuntimeStation, RuntimeStation, int]:
    sim = Simulation(7)
    a, b = runtime_station(sim, cfg(A)), runtime_station(sim, cfg(B))
    for station in (a, b):
        station.runtime.register_application(IM.app, lambda record: Answer(True))
        station.runtime.start()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    sim.run(until_ms=sim.now_ms + 20_000)
    return sim, a, b, key


def results(station: RuntimeStation) -> list[RecordDone]:
    return [r for _, _, r in station.runtime.record_results if isinstance(r, RecordDone)]


def test_a_burst_not_keyed_is_no_failure_and_goes_as_it_was() -> None:
    sim, a, b, key = stations()
    port = Unkeyed(sim, a)
    port.wanted = lambda frames: len(port.taken) < 10 and carries(FrameType.RECORD_FRAGMENT)(frames)
    a.runtime.send_record(key, 1, bytes(700))
    sim.run(until_ms=sim.now_ms + 200_000)
    assert len(port.taken) == 10  # more than the local failures a part may have (0035)
    assert port.taken[0] == port.taken[9]  # the same frames in order, numbers included
    first = next(f for f in port.keyed if carries(FrameType.RECORD_FRAGMENT)(f))
    assert first == port.taken[0]
    assert results(a) == [RecordDone(1, 0, Outcome.ACCEPTED)]
    assert "link_lost" not in kinds(a) + kinds(b)


def test_an_acknowledgement_not_keyed_is_not_lost() -> None:
    sim, a, b, key = stations()
    port = Unkeyed(sim, b)
    port.wanted = lambda frames: not port.taken and carries(FrameType.RECORD_ACK)(frames)
    a.runtime.send_record(key, 1, b"one frame")
    sim.run(until_ms=sim.now_ms + 60_000)
    assert len(port.taken) == 1
    assert results(a) == [RecordDone(1, 0, Outcome.ACCEPTED)]
    sent = [r for r in sim.capture.records if r["station"] == A and r["dir"] == "tx"]
    records = [r for r in sent if types((bytes.fromhex(r["frame"]),)) == [FrameType.RECORD_SINGLE]]
    assert len(records) == 1  # it came in time: the record did not go again


def test_what_was_withdrawn_meanwhile_does_not_come_back() -> None:
    sim, a, _, key = stations()
    port = Unkeyed(sim, a)
    port.wanted = lambda frames: not port.taken and carries(FrameType.RECORD_FRAGMENT)(frames)
    port.meanwhile = lambda: a.runtime.cancel_record(key, 1, 0)
    a.runtime.send_record(key, 1, bytes(700))
    sim.run(until_ms=sim.now_ms + 60_000)
    assert len(port.taken) == 1
    assert not any(carries(FrameType.RECORD_FRAGMENT)(frames) for frames in port.keyed)


def test_nor_does_anything_of_a_channel_that_closed_meanwhile() -> None:
    sim, a, _, key = stations()
    port = Unkeyed(sim, a)
    port.wanted = lambda frames: not port.taken and carries(FrameType.RECORD_FRAGMENT)(frames)

    def close() -> None:
        a.runtime._post(("channels", key), CloseChannel(1))
        a.runtime._drain()

    port.meanwhile = close
    a.runtime.send_record(key, 1, bytes(700))
    sim.run(until_ms=sim.now_ms + 60_000)
    assert len(port.taken) == 1
    assert any(carries(FrameType.CHANNEL_CLOSE)(frames) for frames in port.keyed)
    assert not any(carries(FrameType.RECORD_FRAGMENT)(frames) for frames in port.keyed)


def test_one_copy_of_a_frame_waits_when_its_burst_comes_back() -> None:
    sim, a, _, _ = stations()
    port = Unkeyed(sim, a)
    port.wanted = lambda frames: not port.taken and carries(FrameType.SESSION_REQUEST)(frames)
    a.runtime.sessions.clear()
    peer = a.runtime.connect("QK1A", (IM.app,))
    queue = a.runtime._tx

    def repeat() -> None:  # its machine sends the request again while the radio has it
        session = a.runtime.sessions[peer]
        assert session.state.request is not None
        frame = decode_envelope(port.taken[0][0], CTX)
        assert frame.header.type is FrameType.SESSION_REQUEST
        a.runtime._enqueue(("session", peer), queue._handed[0].frame)
        assert len(queue) == 1

    port.meanwhile = repeat
    while not port.taken:
        sim.run(until_ms=sim.now_ms + 100)
    sim.run(until_ms=sim.now_ms + CHECK_MS)
    requests = [e for e in queue if e.frame.header.type is FrameType.SESSION_REQUEST]
    assert [e.data for e in requests] == [port.taken[0][0]]  # the first, as it was numbered
