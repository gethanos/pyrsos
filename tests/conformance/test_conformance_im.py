# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pyrsos-IM between two gateways over Pyrsos-SIM: M01 to M03, and a message
that survives restarts on both sides (spec 10; T5.3)."""

import random
from dataclasses import replace
from pathlib import Path

import pytest

from pyrsos.apps.im.outbox import State
from pyrsos.codec import DecodeContext, decode_envelope
from pyrsos.codec.registry import Capability, FrameType
from pyrsos.codec.tlv import Tlv
from pyrsos.gateway.im import PYRSOS_IM, TICK_MS, ImService, im_support
from pyrsos.gateway.store import Store, StoreFailed
from pyrsos.sim import Simulation
from pyrsos.state import AppSupport, Outcome, RecordDone, StationConfig
from pyrsos.transport.runtime import RuntimeConfig
from tests.sim.test_runtime_in_simulation import SIM, A, B
from tests.sim_runtime import RuntimeStation, runtime_station

CTX = DecodeContext(256, 128)
GREEK = "Καλησπέρα από την Αθήνα. Η κεραία δουλεύει τελικά, και το σήμα έρχεται καθαρό. " * 4


def config(call: str) -> RuntimeConfig:
    station = StationConfig(call, (SIM,), Capability.DATAGRAM, 20_000, 64)
    return RuntimeConfig(station, (AppSupport(PYRSOS_IM),), auto_accept=True)


OPEN_STORES: list[Store] = []


@pytest.fixture(autouse=True)
def close_stores():  # type: ignore[no-untyped-def]
    yield
    while OPEN_STORES:
        OPEN_STORES.pop().close()


class Gateway:
    def __init__(
        self,
        sim: Simulation,
        call: str,
        store_path: Path,
        seed: int,
        support: AppSupport | None = None,
    ) -> None:
        cfg = config(call)
        if support is not None:
            cfg = replace(cfg, apps=(support,))
        self.station: RuntimeStation = runtime_station(sim, cfg, half_store=None)
        self.store = Store(store_path)
        OPEN_STORES.append(self.store)

        self.im = ImService(
            self.station.runtime, self.store, randbits=random.Random(f"{seed}{call}").getrandbits
        )
        self.station.runtime.start()

    @property
    def runtime(self):  # type: ignore[no-untyped-def]
        return self.station.runtime


def two(tmp_path: Path, seed: int) -> tuple[Simulation, Gateway, Gateway]:
    sim = Simulation(seed)
    a = Gateway(sim, A, tmp_path / "a.sqlite3", seed)
    b = Gateway(sim, B, tmp_path / "b.sqlite3", seed)
    sim.run(until_ms=sim.now_ms + 130_000)
    return sim, a, b


def connect(sim: Simulation, a: Gateway) -> int:
    key = a.runtime.connect(B, (PYRSOS_IM,))
    sim.run(until_ms=sim.now_ms + 60_000)
    return key


def run(sim: Simulation, ms: int) -> None:
    sim.run(until_ms=sim.now_ms + ms)


@pytest.mark.conformance("M01")
def test_M01_greek_multi_fragment_message_exact_text_delivered(tmp_path: Path) -> None:
    sim, a, b = two(tmp_path, 71)
    assert len(GREEK.encode()) > 256  # more than one frame
    uid = a.im.send(B, GREEK)
    connect(sim, a)
    run(sim, 300_000)
    [(peer, message, _)] = b.store.inbox()
    assert (peer, message.uid, message.text) == (A, uid, GREEK)  # exactly the text sent
    assert a.store.outbox_all()[0].state is State.DELIVERED


@pytest.mark.conformance("M02")
def test_M02_invalid_utf8_is_rejected_0x10(tmp_path: Path) -> None:
    sim, a, b = two(tmp_path, 72)
    key = connect(sim, a)
    record = b"\x01" + bytes(12) + b"\xc0\xaf"  # an overlong '/'
    a.runtime.send_record(key, 1, record)
    run(sim, 60_000)
    done = [r for _, _, r in a.runtime.record_results if isinstance(r, RecordDone)]
    assert done == [RecordDone(1, 0, Outcome.REJECTED, 0x10)]
    assert b.store.inbox() == []


@pytest.mark.conformance("M03")
def test_M03_same_uid_in_a_new_session_is_accepted_and_shown_once(tmp_path: Path) -> None:
    sim, a, b = two(tmp_path, 73)
    first = connect(sim, a)
    # A never hears the answer: B stores the message, but A cannot know it.
    a.station.port.drop_rx = lambda f: decode_envelope(f, CTX).header.type is FrameType.RECORD_ACK
    uid = a.im.send(B, "73 de SV1TEU")
    run(sim, 30_000)
    assert len(b.store.inbox()) == 1
    a.runtime.disconnect(first)  # the session ends with the outcome unknown
    run(sim, 60_000)
    assert a.store.outbox_all()[0].state is State.PENDING_RETRY
    a.station.port.drop_rx = None
    connect(sim, a)  # a new session; the retry waits its backoff, then goes
    run(sim, 300_000)
    assert a.store.outbox_all()[0].state is State.DELIVERED
    assert [m.uid for _, m, _ in b.store.inbox()] == [uid]  # shown once
    assert [r.outcome for r in b.im.inbox.log] == ["stored", "duplicate"]


def test_a_message_survives_restarts_on_both_sides(tmp_path: Path) -> None:
    # Run 1: A queues a message with no session, and both gateways stop.
    sim, a, b = two(tmp_path, 74)
    uid = a.im.send(B, "first word")
    a.store.close()
    b.store.close()
    # Run 2: both start again. A sends; B stores it, but A never hears the
    # answer, and both stop again.
    sim, a, b = two(tmp_path, 75)
    a.station.port.drop_rx = lambda f: decode_envelope(f, CTX).header.type is FrameType.RECORD_ACK
    connect(sim, a)
    run(sim, 60_000)
    assert len(b.store.inbox()) == 1
    assert a.store.outbox_all()[0].state is State.SENDING
    a.store.close()
    b.store.close()
    # Run 3: A recovers the message as Pending retry and sends it again with
    # its UID; B recognises it, and A learns it was delivered.
    sim, a, b = two(tmp_path, 76)
    assert a.store.outbox_all()[0].state is State.PENDING_RETRY
    connect(sim, a)
    run(sim, 120_000)
    assert a.store.outbox_all()[0].state is State.DELIVERED
    assert [m.uid for _, m, _ in b.store.inbox()] == [uid]  # exactly one inbox entry


def test_the_service_offers_its_channel_parameter_and_reads_entries(tmp_path: Path) -> None:
    from pyrsos.apps.im.outbox import State as S

    assert im_support(1024).params == (Tlv(0x10, b"\x04\x00"),)
    sim, a, b = two(tmp_path, 77)
    a.im.send(B, "kept")
    entry = a.store.outbox_entry(1)
    assert (entry.state, entry.message.text, entry.peer) == (S.QUEUED, "kept", B)


@pytest.mark.parametrize(
    ("params", "opens"),
    [
        ((Tlv(0x9F, b"x"),), False),  # critical, and Pyrsos-IM does not know it (spec 5.7)
        ((Tlv(0x1F, b"x"),), True),  # not critical: skipped
        ((Tlv(0x90, b"\x04\x00"),), True),  # critical, and known
        ((Tlv(0x10, b"\x04"),), False),  # not a length (spec 10.1)
        ((Tlv(0x10, b"\x00\x00"),), False),
    ],
)
@pytest.mark.parametrize("peer_calls", [True, False])
def test_a_peers_channel_parameters_are_read_in_session_setup(
    tmp_path: Path, params: tuple[Tlv, ...], opens: bool, peer_calls: bool
) -> None:
    """The channel is refused, and the messages for others go on."""
    sim = Simulation(78)
    a = Gateway(sim, A, tmp_path / "a.sqlite3", 78, im_support())
    b = Gateway(sim, B, tmp_path / "b.sqlite3", 78, AppSupport(PYRSOS_IM, params))
    c = Gateway(sim, "SV1CCC", tmp_path / "c.sqlite3", 78, im_support())
    sim.run(until_ms=130_000)
    (b if peer_calls else a).runtime.connect(A if peer_calls else B, (PYRSOS_IM,))
    run(sim, 60_000)
    assert bool(a.runtime.channels_to(B, PYRSOS_IM)) is opens
    a.im.send(B, "for the peer")
    a.runtime.connect("SV1CCC", (PYRSOS_IM,))
    a.im.send("SV1CCC", "for another")
    run(sim, 240_000)
    states = [e.state is State.DELIVERED for e in a.store.outbox_all()]
    assert states == [opens, True]
    assert [m.text for _, m, _ in c.store.inbox()] == ["for another"]


def test_a_store_that_fails_once_does_not_end_the_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sim, a, _ = two(tmp_path, 79)
    pumped: list[int] = []

    def fails() -> None:
        pumped.append(sim.now_ms)
        raise StoreFailed("outbox_open: database is locked")

    monkeypatch.setattr(a.im.outbox, "pump", fails)
    for _ in range(2):
        with pytest.raises(StoreFailed):
            run(sim, 70_000)
    assert len(pumped) == 2 and pumped[1] - pumped[0] == TICK_MS
