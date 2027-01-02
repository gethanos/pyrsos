# SPDX-License-Identifier: AGPL-3.0-or-later
"""The page on the gateway's own computer needs no token, and makes those of the other
devices (decision 0145)."""

import ipaddress
import os
import socket
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from pyrsos.gateway import ending
from pyrsos.gateway.api import local, mac_user, windows_user
from pyrsos.gateway.api.app import create_app
from pyrsos.gateway.api.auth import HERE, HOUR_MS, Clients, token_hash
from pyrsos.gateway.api.local import of_this_user
from pyrsos.gateway.store import Store, StoreFailed
from tests.manual_clock import ManualClock
from tests.unit.gateway.test_api import Api

HOME = "http://127.0.0.1:8080"


@pytest.fixture
def api(tmp_path: Path):  # type: ignore[no-untyped-def]
    a = Api(tmp_path)
    yield a
    a.store.close()


def page(
    api: Api, monkeypatch: pytest.MonkeyPatch, peer: str = "127.0.0.1", mine: bool = True
) -> TestClient:
    monkeypatch.setattr(local, "of_this_user", lambda caller, port: mine)
    return TestClient(create_app(api.gw), base_url=HOME, client=(peer, 50000))


def test_the_page_on_this_computer_over_tls(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    page(api, monkeypatch)
    home = "https://127.0.0.1:8443"
    here = TestClient(create_app(api.gw), base_url=home, client=("127.0.0.1", 50000))
    assert here.post("/api/v1/local", headers={"Origin": home}).status_code == 200
    other = home.replace("https", "http")
    assert here.post("/api/v1/local", headers={"Origin": other}).status_code == 403


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_the_page_on_this_computer_is_an_operators(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    here = page(api, monkeypatch)
    answer = here.post("/api/v1/local", headers={"Origin": HOME})
    token = answer.json()["token"]
    assert answer.status_code == 200 and here.post("/api/v1/local").json()["token"] == token
    you = here.get("/api/v1/status", headers=bearer(token)).json()["you"]
    assert you == {"name": HERE, "role": "operator", "here": True}
    sent = here.post(
        "/api/v1/messages",
        headers=bearer(token) | {"Idempotency-Key": "k"},
        json={"to": "SV1BBB", "text": "hi"},
    )
    assert sent.status_code == 202
    # The token is good for this run alone, and the store does not have it.
    assert api.store.client_by_token(token) is None
    another_run = type(api.gw.clients)(api.store)
    assert another_run.known(token) is None and another_run.here() != token
    assert another_run.known(another_run.here()) == api.gw.clients.known(token)  # one client


@pytest.mark.parametrize(
    ("peer", "headers", "mine"),
    [
        ("192.168.1.7", {}, True),  # another machine
        ("127.0.0.1", {"Host": "radio.example"}, True),  # a site that points its name here
        ("127.0.0.1", {"Origin": "https://radio.example"}, True),  # another site's page
        ("127.0.0.1", {"Origin": "null"}, True),
        ("127.0.0.1", {"Origin": "http://127.0.0.1:9000"}, True),  # another program's page
        ("127.0.0.1", {"X-Forwarded-For": "10.0.0.1"}, True),  # a proxy that says so
        ("127.0.0.1", {}, False),  # a proxy or a person that is another user here
    ],
)
def test_nobody_else_gets_in_without_a_token(
    api: Api, monkeypatch: pytest.MonkeyPatch, peer: str, headers: dict[str, str], mine: bool
) -> None:
    refused = page(api, monkeypatch, peer, mine).post("/api/v1/local", headers=headers)
    assert (refused.status_code, refused.json()) == (403, {"detail": "not_this_computer"})
    assert api.store.client_by_name(HERE) is None


def test_whose_a_connection_is(monkeypatch: pytest.MonkeyPatch) -> None:
    families: list[tuple[Any, str]] = [(socket.AF_INET, "127.0.0.1")]
    if socket.has_ipv6 and (sys.platform != "linux" or Path("/proc/net/tcp6").exists()):
        families.append((socket.AF_INET6, "::1"))
    for family, address in families:
        with socket.socket(family) as server, socket.socket(family) as caller:
            try:
                server.bind((address, 0))
            except OSError:  # IPv6 is there and has no address
                continue
            server.listen()
            caller.connect(server.getsockname()[:2])
            port, end = server.getsockname()[1], caller.getsockname()[:2]
            assert of_this_user(end, port)
            assert not of_this_user((address, port), port)  # no such connection
            with monkeypatch.context() as m:
                if sys.platform == "win32":
                    m.setattr(windows_user, "_mine", lambda pid: pid != os.getpid())
                else:
                    m.setattr(os, "getuid", lambda: 4242)
                assert not of_this_user(end, port)


def socket_info(own: tuple[str, int], other_port: int, tcp: int = 2, state: int = 4) -> bytes:
    """What macOS says of a socket: a socket_fdinfo, with what the gateway reads of it."""
    info = bytearray(mac_user.SIZE)
    address = ipaddress.ip_address(own[0]).packed
    info[mac_user.KIND], info[mac_user.STATE] = tcp, state
    info[mac_user.FAMILY] = 1 if len(address) == 4 else 2
    info[mac_user.OWN_ADDRESS : mac_user.OWN_ADDRESS + 16] = address.rjust(16, b"\0")
    for at, port in ((mac_user.OWN_PORT, own[1]), (mac_user.OTHER_PORT, other_port)):
        info[at : at + 2] = port.to_bytes(2, "big")
    return bytes(info)


def test_what_macos_says_of_a_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    read = mac_user.connection
    assert read(socket_info(("127.0.0.1", 50_000), 8_080)) == ("127.0.0.1", 50_000, 8_080)
    assert read(socket_info(("::1", 50_000), 8_080)) == ("::1", 50_000, 8_080)
    assert read(socket_info(("127.0.0.1", 50_000), 8_080, tcp=1)) is None  # not TCP
    assert read(socket_info(("127.0.0.1", 50_000), 8_080, state=1)) is None  # it listens
    assert read(b"") is None
    ours = [("127.0.0.1", 50_000, 8_080)]
    monkeypatch.setattr(mac_user, "_connections", lambda: iter(ours))
    assert mac_user.of_this_user(("127.0.0.1", 50_000), 8_080)
    assert mac_user.of_this_user(("::ffff:127.0.0.1", 50_000), 8_080)
    for caller, port in ((("127.0.0.1", 50_001), 8_080), (("127.0.0.1", 50_000), 8_081)):
        assert not mac_user.of_this_user(caller, port)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' users")
def test_a_program_of_the_system_is_another_user() -> None:
    assert windows_user._mine(os.getpid())
    assert not windows_user._mine(4)  # Windows itself
    assert not windows_user._mine(0xFFFF_FFFC)  # there is none


def row(v6: bool, state: int, own: tuple[str, int], other: tuple[str, int], pid: int) -> bytes:
    def end(at: tuple[str, int]) -> bytes:
        address = socket.inet_pton(socket.AF_INET6 if v6 else socket.AF_INET, at[0])
        return address + bytes(4 if v6 else 0) + at[1].to_bytes(2, "big") + b"\x55\x66"

    first, last = state.to_bytes(4, "little"), pid.to_bytes(4, "little")
    ends = end(own) + end(other)
    return ends + first + last if v6 else first + ends + last


@pytest.mark.parametrize(("v6", "here"), [(False, "127.0.0.1"), (True, "::1")])
def test_windows_table_of_connections_names_the_caller_alone(v6: bool, here: str) -> None:
    me, gateway = (here, 50_321), (here, 8_080)
    rows = [
        row(v6, 5, gateway, me, 1),  # the gateway's own end
        row(v6, 5, me, gateway, 2),
        row(v6, 8, me, gateway, 3),  # closing
        row(v6, 5, me, (here, 8_081), 4),
        row(v6, 5, (here, 50_322), gateway, 5),
    ]
    table = len(rows).to_bytes(4, "little") + b"".join(rows)
    assert windows_user.processes_in(table, v6, me, 8_080) == {2}
    assert windows_user.processes_in(bytes(4), v6, me, 8_080) == set()


def test_an_operator_makes_and_revokes_the_tokens_of_other_devices(api: Api) -> None:
    operator = api.h("operator")
    add = {"name": " phone ", "role": "operator"}
    made = api.http.post("/api/v1/clients", headers=operator, json=add)
    token = made.json()["token"]
    assert made.status_code == 201 and token.startswith("pyr_")
    assert api.http.post("/api/v1/clients", headers=operator, json=add).status_code == 409
    listed = api.http.get("/api/v1/clients", headers=operator).json()
    phone = listed["clients"][-1]
    assert (phone["name"], phone["role"], phone["used"]) == ("phone", "operator", None)
    assert phone["made"] is not None
    assert listed["network"] is None and token not in str(listed)
    ended: list[int] = []

    def watch() -> None:
        with api.http.websocket_connect("/api/v1/events") as ws:
            ws.send_json({"token": token})
            assert ws.receive_json()["type"] == "hello"
            ready.set()
            try:
                ws.receive_json()
            except WebSocketDisconnect as e:
                ended.append(e.code)

    ready, watcher = threading.Event(), threading.Thread(target=watch)
    watcher.start()
    assert ready.wait(10)
    gone = api.http.post("/api/v1/clients/revoke", headers=operator, json={"name": "phone"})
    watcher.join(10)
    assert gone.status_code == 204 and ended == [4401]  # it hears nothing more
    assert api.http.get("/api/v1/status", headers=bearer(token)).status_code == 401
    again = api.http.post("/api/v1/clients", headers=operator, json=add)
    assert again.status_code == 201 and again.json()["token"] != token


def test_a_token_revoked_by_the_command_ends_its_stream(api: Api) -> None:
    token = api.gw.clients.issue("phone", "user")
    assert token is not None
    with api.http.websocket_connect("/api/v1/events") as ws:
        ws.send_json({"token": token})
        assert ws.receive_json()["type"] == "hello"
        # The command is another process: it changes the store and tells the gateway nothing.
        with Store(api.gw.config.store_path) as of_the_command:
            assert Clients(of_the_command).revoke("phone")
        api.gw.events.publish("message.received", {"text": "not for the phone"})
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    assert closed.value.code == 4401


def test_a_store_that_fails_ends_the_stream(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    token = api.gw.clients.issue("phone", "user")

    def fails(token: str) -> None:
        raise StoreFailed("client_by_token: disk I/O error")

    with api.http.websocket_connect("/api/v1/events") as ws:
        ws.send_json({"token": token})
        assert ws.receive_json()["type"] == "hello"
        monkeypatch.setattr(api.gw.clients, "known", fails)
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    assert closed.value.code == 1013


def test_a_token_that_is_no_text_is_no_token(api: Api) -> None:
    with api.http.websocket_connect("/api/v1/events") as ws:
        ws.send_text('{"token": "\\ud800"}')
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    assert closed.value.code == 4401


def test_nothing_describes_the_api_to_a_stranger(api: Api) -> None:
    for path in ("/openapi.json", "/docs", "/redoc"):
        assert api.http.get(path).status_code == 404


def test_this_computer_is_no_device_to_revoke(api: Api) -> None:
    operator = api.h("operator")
    api.gw.clients.here()
    names = [c["name"] for c in api.http.get("/api/v1/clients", headers=operator).json()["clients"]]
    assert HERE not in names
    revoked = api.http.post("/api/v1/clients/revoke", headers=operator, json={"name": HERE})
    added = api.http.post(
        "/api/v1/clients", headers=operator, json={"name": HERE, "role": "viewer"}
    )
    assert (revoked.status_code, added.status_code) == (404, 409)


def test_only_an_operator_sees_or_makes_tokens(api: Api) -> None:
    for role, status in (("viewer", 403), ("user", 403), (None, 401)):
        headers = {} if role is None else api.h(role)
        body = {"name": "x", "role": "viewer"}
        assert api.http.get("/api/v1/clients", headers=headers).status_code == status
        for path, sent in (("", body), ("/revoke", {"name": "viewer"})):
            answer = api.http.post("/api/v1/clients" + path, headers=headers, json=sent)
            assert answer.status_code == status
    for bad in ({"name": "  ", "role": "user"}, {"name": "x", "role": "root"}):
        assert (
            api.http.post("/api/v1/clients", headers=api.h("operator"), json=bad).status_code == 422
        )


def test_the_operator_sees_which_devices_are_in_use(tmp_path: Path) -> None:
    clock = ManualClock(utc=1_800_000_000)
    with Store(tmp_path / "s.sqlite3") as store:
        store.client_add("old", "operator", token_hash("old one"), None)  # before times were kept
        clients = Clients(store, clock)
        token = clients.issue("phone", "user")
        assert token is not None and clients.known("wrong") is None
        assert store.client_times() == {"old": (None, None), "phone": (1_800_000_000, None)}
        for ms in (0, 60_000, HOUR_MS):  # written once an hour, not with each request
            clock.advance(ms)
            clock.utc = 1_800_000_000 + clock.now_ms // 1000
            assert clients.known(token) is not None
            seen = store.client_times()["phone"][1]
            assert seen == 1_800_000_000 + (0 if clock.now_ms < HOUR_MS else clock.now_ms // 1000)
        assert clients.revoke("phone") and clients.issue("phone", "user")
        assert store.client_times()["phone"][1] is None  # it is another device's token now


def test_a_device_comes_in_although_the_store_cannot_note_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fails(client: int, utc_s: int | None) -> None:
        raise StoreFailed("client_used: database or disk is full")

    with Store(tmp_path / "s.sqlite3") as store:
        clients = Clients(store)
        token = clients.issue("phone", "user")
        monkeypatch.setattr(store, "client_used", fails)
        assert token is not None and clients.known(token) is not None


def test_the_page_on_this_computer_ends_what_an_icon_started(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Decision 0165. What a terminal started ends in the terminal.
    ended: list[bool] = []
    monkeypatch.setattr(ending, "end_soon", lambda: ended.append(True))
    here = page(api, monkeypatch)
    operator = bearer(here.post("/api/v1/local").json()["token"])
    for icon in (False, True):
        monkeypatch.setattr(ending, "_from_the_page", icon)
        assert here.get("/api/v1/status", headers=operator).json()["can_end"] is icon
        assert here.post("/api/v1/end", headers=operator).status_code == (202 if icon else 403)
    another = api.h("operator")  # another device could not start it again
    assert not here.get("/api/v1/status", headers=another).json()["can_end"]
    assert here.post("/api/v1/end", headers=another).status_code == 403
    assert ended == [True]
