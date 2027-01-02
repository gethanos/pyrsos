# SPDX-License-Identifier: AGPL-3.0-or-later
"""The gateway on the local network, by the operator's choice (decision 0146)."""

import asyncio
import contextlib
import ctypes
import json
import socket
import urllib.error
import urllib.request
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from pyrsos.gateway import mac_network
from pyrsos.gateway import network as module
from pyrsos.gateway.__main__ import serve_app
from pyrsos.gateway.api.app import create_app
from pyrsos.gateway.config import ApiConfig, ConfigError, load_config
from pyrsos.gateway.network import LocalOnly, Network, is_local, own_addresses
from pyrsos.gateway.store import Store
from tests.unit.gateway.test_api import Api

NEAR = ("127.0.0.1", "192.168.1.7", "10.1.2.3", "172.31.0.1", "169.254.3.4", "::ffff:10.0.0.1")
NEAR6 = ("::1", "fd00::7", "fe80::1%eth0")
FAR = ("203.0.113.7", "8.8.8.8", "172.32.0.1", "100.64.0.1", "2001:db8::1", "::ffff:8.8.8.8", "?")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def store(tmp_path: Path):  # type: ignore[no-untyped-def]
    with Store(tmp_path / "g.sqlite3") as s:
        yield s


def test_what_a_local_address_is() -> None:
    assert all(is_local(a) for a in NEAR + NEAR6) and not any(is_local(a) for a in FAR)
    assert all(is_local(a) and not a.startswith("127.") for a in own_addresses())


def test_the_addresses_of_a_mac_are_those_that_lead_to_a_network() -> None:
    def one(name: str, address: str, flags: int = 1, family: int = 2) -> mac_network.Interface:
        at = mac_network.Address(16, family, 0, tuple(socket.inet_aton(address)))
        return mac_network.Interface(None, name.encode(), flags, ctypes.pointer(at))

    there = [
        one("lo0", "127.0.0.1"),
        one("en0", "192.168.1.20"),
        one("en0", "10.0.0.9", family=30),  # IPv6
        one("en5", "192.168.1.21", flags=0),  # it is off
        one("utun3", "10.8.0.2", flags=0x11),  # a VPN
        one("bridge100", "192.168.64.1"),  # virtual machines
        mac_network.Interface(None, b"en7", 1, None),
        one("en10", "192.168.2.5"),
    ]
    for at, after in pairwise(there):
        at.next = ctypes.pointer(after)
    found = list(mac_network.addresses(ctypes.pointer(there[0])))
    assert found == ["127.0.0.1", "192.168.1.20", "192.168.2.5"]


def app() -> FastAPI:
    a = FastAPI()

    @a.get("/")
    async def page() -> str:
        return "page"

    @a.websocket("/ws")
    async def ws(ws: WebSocket) -> None:
        await ws.accept()
        await ws.send_text("hello")
        await ws.close()

    return a


@pytest.mark.parametrize("peer", ["192.168.1.7", "203.0.113.7"])
def test_without_tls_only_a_local_network_is_served(peer: str) -> None:
    near = is_local(peer)
    plain = TestClient(LocalOnly(app()), client=(peer, 5000))
    answer = plain.get("/")
    assert answer.status_code == (200 if near else 403)
    if near:
        with plain.websocket_connect("/ws") as ws:
            assert ws.receive_text() == "hello"
    else:
        assert answer.json() == {"detail": "https_required"}
        with pytest.raises(WebSocketDisconnect), plain.websocket_connect("/ws"):
            pass
    tls = TestClient(LocalOnly(app()), base_url="https://gw", client=(peer, 5000))
    assert tls.get("/").status_code == 200


def test_the_choice_is_kept_and_the_station_file_comes_first(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "own_addresses", lambda: ["192.168.1.20"])
    port = free_port()
    network = Network(ApiConfig(port=port), store)
    assert network.sockets() is None and not network.open and network.urls() == []
    network.choose(True)
    assert network.changed.is_set()
    (listening,) = network.sockets() or []
    listening.close()
    assert not network.changed.is_set()
    assert network.view() == {
        "open": True,
        "by_file": False,
        "encrypted": False,
        "urls": [f"http://192.168.1.20:{port}/"],
    }
    assert store.on_network()  # also when the gateway starts again
    network.choose(True)
    assert not network.changed.is_set()  # nothing to change
    network.choose(False)
    assert network.sockets() is None and not network.open and not store.on_network()
    cert = Path("c.pem")
    by_file = Network(ApiConfig("0.0.0.0", port, cert, cert), store)
    assert by_file.sockets() is None and by_file.by_file
    assert by_file.urls() == [f"https://192.168.1.20:{port}/"]


def test_a_port_in_use_leaves_it_closed(store: Store) -> None:
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        network = Network(ApiConfig(port=other.getsockname()[1]), store)
        network.choose(True)
        with pytest.raises(OSError):
            network.sockets()
        assert not network.open
        network.give_up()
        assert not store.on_network() and network.sockets() is None


def test_one_half_of_a_certificate_is_an_error(tmp_path: Path) -> None:
    station = tmp_path / "s.toml"
    station.write_text(
        '[station]\ncallsign = "SV1AAA"\n[radio]\nkind = "sim"\n[store]\npath = "a.sqlite3"\n'
        '[api]\ntls_cert = "c.pem"\n'
    )
    with pytest.raises(ConfigError, match="go together"):
        load_config(station)


def test_an_operator_opens_it_on_the_page(tmp_path: Path) -> None:
    api = Api(tmp_path)
    try:
        operator, opened = api.h("operator"), {"open": True}
        url = "/api/v1/network"
        assert api.http.post(url, headers=operator, json=opened).status_code == 409  # the demo
        api.gw.network = Network(ApiConfig(), api.store)
        assert api.http.post(url, headers=api.h("user"), json=opened).status_code == 403
        assert api.http.post(url, json=opened).status_code == 401
        assert not api.store.on_network()
        assert api.http.post(url, headers=operator, json=opened).status_code == 202
        assert api.store.on_network() and api.gw.network.changed.is_set()
        told = api.http.get("/api/v1/clients", headers=operator).json()["network"]
        assert told["open"] is False  # not before it listens there
        api.gw.network = Network(ApiConfig("0.0.0.0"), api.store)
        assert api.http.post(url, headers=operator, json={"open": False}).status_code == 409
    finally:
        api.store.close()


def test_it_listens_anew_when_the_operator_chooses(store: Store) -> None:
    addresses = own_addresses()
    if not addresses:
        pytest.skip("this computer has no address on a local network")
    port = free_port()
    network = Network(ApiConfig(port=port), store)
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def ask(host: str) -> Any:
        try:
            with direct.open(f"http://{host}:{port}/", timeout=2) as answer:
                return json.loads(answer.read())
        except (urllib.error.URLError, OSError):
            return None

    async def go() -> None:
        ended = asyncio.Event()

        async def serve() -> None:
            while not ended.is_set():
                sockets = network.sockets()
                await serve_app(app(), network.api, (ended, network.changed), sockets)

        serving = asyncio.create_task(serve())
        for open_ in (False, True, False):
            network.choose(open_)
            for _ in range(100):
                near = await asyncio.to_thread(ask, "127.0.0.1")
                away = await asyncio.to_thread(ask, addresses[0])
                if near == "page" and (away == "page") is open_:
                    break
                await asyncio.sleep(0.05)
            assert near == "page" and (away == "page") is open_
        ended.set()
        await asyncio.wait_for(serving, 10)

    asyncio.run(go())


def test_a_long_message_on_the_event_stream_is_not_read(tmp_path: Path) -> None:
    connect = pytest.importorskip("websockets.sync.client").connect
    api, port = Api(tmp_path), free_port()

    def ask(size: int) -> int:
        with connect(f"ws://127.0.0.1:{port}/api/v1/events", proxy=None) as ws:
            ws.send(json.dumps({"token": "x" * size}))
            with contextlib.suppress(Exception):
                ws.recv(timeout=10)
            return int(ws.close_code)

    async def go() -> None:
        ended = asyncio.Event()
        serving = asyncio.create_task(serve_app(create_app(api.gw), ApiConfig(port=port), (ended,)))
        while not await asyncio.to_thread(listening, port):
            await asyncio.sleep(0.05)
        assert await asyncio.to_thread(ask, 1_000) == 4401  # read, and no token of ours
        assert await asyncio.to_thread(ask, 100_000) == 1009  # too big to be read
        ended.set()
        await asyncio.wait_for(serving, 10)

    try:
        asyncio.run(go())
    finally:
        api.store.close()


def listening(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0
