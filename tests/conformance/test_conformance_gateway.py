# SPDX-License-Identifier: AGPL-3.0-or-later
"""Gateway conformance: G02, a restart in the middle of a transmission (spec 13.3;
T5.4)."""

import random
from pathlib import Path

import pytest

from pyrsos.apps.im.outbox import State
from pyrsos.codec import DecodeContext, decode_envelope
from pyrsos.codec.registry import FrameType
from pyrsos.gateway.im import PYRSOS_IM, ImService
from pyrsos.gateway.startup import start
from pyrsos.gateway.store import Store
from pyrsos.gateway.txcontrol import SimRadio, run_now
from pyrsos.sim import Simulation
from tests.conformance.test_conformance_im import B, config
from tests.sim.test_runtime_in_simulation import A
from tests.sim_runtime import runtime_station

CTX = DecodeContext(256, 128)


def record_frames_sent(sim: Simulation, station: str, since_ms: int) -> int:
    return sum(
        1
        for r in sim.capture.records
        if r["station"] == station
        and r["dir"] == "tx"
        and r["t"] >= since_ms
        and decode_envelope(bytes.fromhex(r["frame"]), CTX).header.type
        in (FrameType.RECORD_SINGLE, FrameType.RECORD_FRAGMENT)
    )


@pytest.mark.conformance("G02")
def test_G02_restart_mid_transmission_releases_ptt_and_replays_nothing_blindly(
    tmp_path: Path,
) -> None:
    station_file = tmp_path / "station.toml"
    station_file.write_text(
        f'[station]\ncallsign = "{A}"\n[radio]\nkind = "sim"\n[store]\npath = "a.sqlite3"\n',
        encoding="utf-8",
    )
    radio = SimRadio()
    # Run 1: A sends a long message and stops dead while its radio is keyed.
    sim = Simulation(81)
    a = runtime_station(sim, config(A), radio=radio)
    b = runtime_station(sim, config(B))
    store_a, store_b = Store(tmp_path / "a.sqlite3"), Store(tmp_path / "b.sqlite3")
    im_a = ImService(a.runtime, store_a, randbits=random.Random(1).getrandbits)
    ImService(b.runtime, store_b, randbits=random.Random(2).getrandbits)
    a.runtime.start()
    b.runtime.start()
    sim.run(until_ms=130_000)
    a.runtime.connect(B, (PYRSOS_IM,))
    sim.run(until_ms=sim.now_ms + 60_000)
    uid = im_a.send(B, "Κ" * 600)  # several fragments
    while not radio.keyed:  # until a fragment is on the air
        sim.run(until_ms=sim.now_ms + 50)
    store_a.close()
    store_b.close()
    assert radio.keyed  # the gateway died with PTT keyed
    keyed_before = radio.keyed_count

    # Run 2: A's gateway starts again on the same radio and store.
    async def open_radio(config: object) -> SimRadio:
        return radio

    started = run_now(start(station_file, open_radio, lambda: 0, to_stderr=False))
    assert not radio.keyed and started.inhibited is None  # released and verified first
    sim = Simulation(82)
    a = runtime_station(sim, config(A), radio=radio)
    b = runtime_station(sim, config(B))
    store_b = Store(tmp_path / "b.sqlite3")
    im_a = ImService(a.runtime, started.store)
    im_b = ImService(b.runtime, store_b)
    assert started.store.outbox_all()[0].state is State.PENDING_RETRY  # not Sending any more
    a.runtime.start()
    b.runtime.start()
    sim.run(until_ms=300_000)
    # No session yet: nothing of the message went out again on its own.
    assert record_frames_sent(sim, A, 0) == 0 and radio.keyed_count == keyed_before + sum(
        1 for r in sim.capture.records if r["station"] == A and r["dir"] == "tx"
    )
    # A new session: the message is sent again through it, with its UID.
    resume = sim.now_ms
    a.runtime.connect(B, (PYRSOS_IM,))
    sim.run(until_ms=sim.now_ms + 900_000)
    assert record_frames_sent(sim, A, resume) > 0
    assert started.store.outbox_all()[0].state is State.DELIVERED
    assert [m.uid for _, m, _ in store_b.inbox()] == [uid]
    assert im_b.inbox.log[-1].outcome == "stored"
    started.store.close()
    store_b.close()


# ------------------------------------------------------- the API (T5.5)


@pytest.mark.conformance("G01")
def test_G01_browser_reconnect_with_the_same_idempotency_key_sends_once(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from pyrsos.gateway.api.app import Gateway, create_app
    from pyrsos.gateway.api.auth import new_token, token_hash
    from pyrsos.gateway.config import GatewayConfig, RadioConfig

    sim = Simulation(83)
    a = runtime_station(sim, config(A))
    b = runtime_station(sim, config(B))
    store_a, store_b = Store(tmp_path / "a.sqlite3"), Store(tmp_path / "b.sqlite3")
    im_a = ImService(a.runtime, store_a, randbits=random.Random(3).getrandbits)
    ImService(b.runtime, store_b, randbits=random.Random(4).getrandbits)
    token = new_token()
    store_a.client_add("browser", "user", token_hash(token), None)
    gw = Gateway(
        GatewayConfig(A, RadioConfig("sim"), tmp_path / "a.sqlite3"), a.runtime, store_a, im_a
    )
    http = TestClient(create_app(gw))
    a.runtime.start()
    b.runtime.start()
    sim.run(until_ms=130_000)
    a.runtime.connect(B, (PYRSOS_IM,))
    sim.run(until_ms=sim.now_ms + 60_000)
    headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": "draft-17"}
    body = {"to": B, "text": "73 de SV1TEU, same time tomorrow?"}
    first = http.post("/api/v1/messages", headers=headers, json=body)
    sim.run(until_ms=sim.now_ms + 2_000)  # the browser loses its connection here
    again = http.post("/api/v1/messages", headers=headers, json=body)  # and sends it again
    sim.run(until_ms=sim.now_ms + 300_000)
    assert first.status_code == 202 and again.status_code == 200
    assert first.json()["uid"] == again.json()["uid"]
    assert len(store_a.outbox_all()) == 1 and store_a.outbox_all()[0].state is State.DELIVERED
    assert len(store_b.inbox()) == 1
    singles = [
        r
        for r in sim.capture.records
        if r["station"] == A
        and r["dir"] == "tx"
        and decode_envelope(bytes.fromhex(r["frame"]), CTX).header.type is FrameType.RECORD_SINGLE
    ]
    assert len(singles) == 1  # one transmission of the message
    store_a.close()
    store_b.close()


@pytest.mark.conformance("G03")
def test_G03_an_unauthenticated_remote_client_gets_no_access(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from pyrsos.gateway.api.app import Gateway, create_app
    from pyrsos.gateway.config import GatewayConfig, RadioConfig, load_config
    from pyrsos.gateway.network import LocalOnly

    sim = Simulation(84)
    a = runtime_station(sim, config(A))
    store = Store(tmp_path / "a.sqlite3")
    gw = Gateway(
        GatewayConfig(A, RadioConfig("sim"), tmp_path / "a.sqlite3"),
        a.runtime,
        store,
        ImService(a.runtime, store),
    )
    remote = TestClient(create_app(gw), client=("203.0.113.7", 50123))
    paths = [
        "/api/v1/status",
        "/api/v1/radio",
        "/api/v1/stations",
        "/api/v1/sessions",
        "/api/v1/messages",
    ]
    for path in paths:
        assert remote.get(path).status_code == 401
    assert (
        remote.post(
            "/api/v1/messages", headers={"Idempotency-Key": "x"}, json={"to": B, "text": "x"}
        ).status_code
        == 401
    )
    assert remote.post("/api/v1/sessions", json={"peer": B}).status_code == 401
    assert store.outbox_all() == [] and a.runtime.sessions == {}
    # And it cannot be reached at all unless the operator chose so; without TLS, only from
    # a local network.
    station = tmp_path / "station.toml"
    station.write_text(
        f'[station]\ncallsign = "{A}"\n[radio]\nkind = "sim"\n[store]\npath = "a.sqlite3"\n'
        '[api]\nlisten = "0.0.0.0"\n',
        encoding="utf-8",
    )
    assert load_config(station).api.tls_cert is None  # explicit, and then
    path = "/api/v1/status"
    beyond = TestClient(LocalOnly(create_app(gw)), client=("203.0.113.7", 50123))
    near = TestClient(LocalOnly(create_app(gw)), client=("192.168.1.7", 50123))
    assert (beyond.get(path).status_code, near.get(path).status_code) == (403, 401)
    station.write_text(
        f'[station]\ncallsign = "{A}"\n[radio]\nkind = "sim"\n[store]\npath = "a.sqlite3"\n'
        '[api]\nlisten = "0.0.0.0"\ntls_cert = "cert.pem"\ntls_key = "key.pem"\n',
        encoding="utf-8",
    )
    assert load_config(station).api.listen == "0.0.0.0"  # explicit, and with TLS
    assert load_config_default(tmp_path).api.listen == "127.0.0.1"  # the default: local only
    store.close()


def load_config_default(tmp_path: Path):  # type: ignore[no-untyped-def]
    from pyrsos.gateway.config import load_config

    station = tmp_path / "default.toml"
    station.write_text(
        f'[station]\ncallsign = "{A}"\n[radio]\nkind = "sim"\n[store]\npath = "a.sqlite3"\n',
        encoding="utf-8",
    )
    return load_config(station)
