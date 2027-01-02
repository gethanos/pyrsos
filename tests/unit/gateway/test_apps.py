# SPDX-License-Identifier: AGPL-3.0-or-later
"""The apps an operator adds: their file, what the store keeps of them, their records and the
endpoints (decision 0168)."""

import base64
import hashlib
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from pyrsos.codec import ProfileRef
from pyrsos.codec.registry import AppProfileId
from pyrsos.gateway.api.app import Gateway, create_app
from pyrsos.gateway.api.auth import new_token, token_hash
from pyrsos.gateway.appbox import NO_WEBRTC, boxed
from pyrsos.gateway.appfile import FILE_MAX, NotAnApp, read_app
from pyrsos.gateway.apps import RECORD_MAX, REST_MS, TRANSFER_MAX, WORK_MS, AppRefused, Apps
from pyrsos.gateway.config import GatewayConfig, RadioConfig
from pyrsos.gateway.events import EventBus
from pyrsos.gateway.im import ImService
from pyrsos.gateway.registered import REGISTERED
from pyrsos.gateway.store import Store, StoreFailed
from pyrsos.gateway.store import sqlite as store_module
from pyrsos.sim import Simulation
from pyrsos.state import Phase
from tests.conformance.test_conformance_im import config
from tests.sim.test_runtime_in_simulation import A, B, sent_types
from tests.sim_runtime import runtime_station

C = "QC3CC"

WEATHER: dict[str, Any] = {
    "name": "Weather report",
    "release": "1.0",
    "author": "SV1TEU",
    "licence": "AGPL-3.0-or-later",
    "profile": "0x9A41",
    "version": 1,
    "identity": "5f3c0a9be1d27488",
}


def page(**changes: Any) -> bytes:
    block = json.dumps({k: v for k, v in {**WEATHER, **changes}.items() if v is not None})
    return (
        "<!doctype html><meta charset=utf-8><title>x</title>"
        f'<script type="application/json" id="pyrsos-app">{block}</script><p>Καιρός</p>'
    ).encode()


# ------------------------------------------------------------------- the file


def test_an_app_names_itself() -> None:
    app = read_app(page(later="ignored"))
    assert (app.name, app.release, app.author, app.licence) == (
        "Weather report",
        "1.0",
        "SV1TEU",
        "AGPL-3.0-or-later",
    )
    assert app.profile == ProfileRef(0x9A41, 1)
    assert app.identity == bytes.fromhex("5f3c0a9be1d27488")
    assert app.page.encode() == page(later="ignored")


@pytest.mark.parametrize(
    ("data", "why"),
    [
        (b"", "one block"),
        (b"<p>a page</p>", "one block"),
        (page() + page(), "one block"),
        (b'<script id="pyrsos-app">{}</script>', "one block"),  # the browser would run it
        (b'<script type="application/json" id="pyrsos-app">{</script>', "not JSON"),
        (b'<script type="application/json" id="pyrsos-app">[1]</script>', "not a JSON object"),
        (b"\xff\xfe", "UTF-8"),
        (page() + b" " * FILE_MAX, "larger"),
        (page(name=None), "'name'"),
        (page(name="  "), "'name'"),
        (page(name="x" * 61), "'name'"),
        (page(name="two\nlines"), "'name'"),
        (page(author="SV1TEU\u202egnp"), "'author'"),  # turns the text around
        (page(release=1), "'release'"),
        (page(profile="0x0001"), "not a number for an app"),  # Pyrsos-IM's
        (page(profile="0x00FF"), "not a number for an app"),
        (page(profile=0x9A41), "'profile'"),
        (page(profile="0x9A4"), "'profile'"),
        (page(version=0), "'version'"),
        (page(version=256), "'version'"),
        (page(version=True), "'version'"),
        (page(identity="5f3c0a9be1d2748"), "'identity'"),
        (page(identity="0" * 16), "zeros"),
    ],
)
def test_what_is_no_app(data: bytes, why: str) -> None:
    with pytest.raises(NotAnApp, match=why):
        read_app(data)


# ----------------------------------------------------------- two stations


class Station:
    def __init__(self, sim: Simulation, call: str, path: Path) -> None:
        self.sim, self.call, self.path = sim, call, path
        self.station = runtime_station(sim, config(call))
        self.runtime = self.station.runtime
        self.store = Store(path)
        self.im = ImService(self.runtime, self.store)
        self.apps = Apps(self.runtime, self.store)
        self.told: list[tuple[str, dict[str, Any]]] = []
        self.apps.listeners.append(lambda kind, data: self.told.append((kind, data)))
        self.runtime.start()

    def add(self, on: bool = True, **changes: Any) -> int:
        app = self.apps.add(read_app(page(**changes))).id
        self.apps.turn(app, on)
        return app

    def outcomes(self, app: int = 1) -> list[tuple[str, str, str | None]]:
        """Oldest first."""
        return [(s.key, s.state, s.reason) for s in reversed(self.store.app_sent(app))]

    def got(self, app: int = 1) -> list[tuple[str, bytes]]:
        return [(r.peer, r.data) for r in self.store.app_records(app, 0, 1_000)]


class Pair:
    def __init__(self, tmp_path: Path) -> None:
        self.sim = Simulation(5)
        self.a = Station(self.sim, A, tmp_path / "a.sqlite3")
        self.b = Station(self.sim, B, tmp_path / "b.sqlite3")
        self.run(130)

    def run(self, seconds: float) -> None:
        self.sim.run(until_ms=self.sim.now_ms + round(seconds * 1_000))

    def connect(self, call: str = B, station: Station | None = None) -> int:
        from pyrsos.gateway.im import PYRSOS_IM

        key = self.a.runtime.connect(call, (PYRSOS_IM,))
        for _ in range(180):
            self.run(1)
            peers = [s for s in (station or self.b).runtime.sessions.values() if s.up]
            if self.a.runtime.sessions[key].up and peers:
                return key
        raise AssertionError("no session")


@pytest.fixture
def pair(tmp_path: Path):  # type: ignore[no-untyped-def]
    p = Pair(tmp_path)
    yield p
    p.a.store.close()
    p.b.store.close()


def test_a_record_goes_from_app_to_app_beside_a_message(pair: Pair) -> None:
    a, b = pair.a, pair.b
    app = a.add()
    assert b.add() == app
    pair.connect()
    sent, new = a.apps.send(app, "k1", B, b"21.5 C")
    assert new and sent.state == "queued"  # it waits for its channel
    a.im.send(B, "hello")
    a.apps.send(app, "k2", B, b"1013 hPa " * 100)
    pair.run(120)
    assert a.outcomes() == [("k1", "accepted", None), ("k2", "accepted", None)]
    assert b.got() == [(A, b"21.5 C"), (A, b"1013 hPa " * 100)]
    assert [m.text for _, m, _ in b.store.inbox()] == ["hello"]
    assert sent_types(pair.sim, A).count(0x26) == 1  # one CHANNEL_OPEN for both
    assert [d for k, d in b.told if k == "record"] == [
        {"app": app, "id": 1, "from": A},
        {"app": app, "id": 2, "from": A},
    ]
    assert [d for k, d in a.told if k == "result"] == [
        {"app": app, "key": key, "state": "accepted", "reason": None} for key in ("k1", "k2")
    ]
    # B answers on the channel that is there.
    b.apps.send(app, "k", A, b"thanks")
    pair.run(60)
    assert a.got() == [(B, b"thanks")] and sent_types(pair.sim, B).count(0x26) == 0


def test_a_record_stays_until_the_app_is_finished_with_it(pair: Pair) -> None:
    a, b = pair.a, pair.b
    app = a.add()
    b.add()
    pair.connect()
    for n in range(3):
        a.apps.send(app, f"k{n}", B, bytes([n + 1]))
    pair.run(120)
    assert [r.id for r in b.store.app_records(app, 0, 10)] == [1, 2, 3]
    assert b.store.app_finished(app, 2) == 1 and b.store.app_finished(app, 2) == 0
    b.store.close()
    b.store = Store(b.path)  # the gateway started again
    assert [r.id for r in b.store.app_records(app, 0, 10)] == [1, 3]
    assert [r.id for r in b.store.app_records(app, 1, 10)] == [3]


@pytest.mark.parametrize(
    ("there", "why"),
    [
        (None, "status_1"),
        ({"on": False}, "status_1"),
        ({"version": 2}, "status_2"),
        ({"identity": "00000000000000aa"}, "status_2"),
    ],
    ids=["not there", "off", "another version", "another app"],
)
def test_the_other_station_refuses(pair: Pair, there: dict[str, Any] | None, why: str) -> None:
    a, b = pair.a, pair.b
    app = a.add()
    if there is not None:
        b.add(**there)
    pair.connect()
    for key in ("k1", "k2"):
        a.apps.send(app, key, B, b"x")
    pair.run(60)
    assert a.outcomes() == [("k1", "not_sent", why), ("k2", "not_sent", why)]
    a.im.send(B, "still here")
    pair.run(60)
    assert len(b.store.inbox()) == 1


def test_what_an_app_may_not_send(pair: Pair) -> None:
    a = pair.a
    app = a.add(on=False)

    def refused(data: bytes = b"x", key: str = "k", peer: str = B) -> str:
        with pytest.raises(AppRefused) as e:
            a.apps.send(app, key, peer, data)
        return e.value.code

    assert refused() == "app_off"
    a.apps.turn(app, True)
    assert refused() == "no_session"
    pair.b.add()
    pair.connect()
    assert refused(b"") == refused(bytes(RECORD_MAX + 1)) == "record_size"
    a.runtime.channel_busy(True, a.runtime.now())
    for n in range(8):
        a.apps.send(app, f"k{n}", B, bytes([n]))
    assert refused(key="k8") == "too_many_waiting"
    assert refused(b"other", key="k3") == "key_used"
    sent, new = a.apps.send(app, "k3", B, bytes([3]))  # the same again
    assert not new and sent.state == "queued"
    a.runtime.channel_busy(False, a.runtime.now())
    pair.run(120)
    assert [s for _, s, _ in a.outcomes()] == ["accepted"] * 8
    assert [d for _, d in pair.b.got()] == [bytes([n]) for n in range(8)]


def test_turned_off_while_records_wait_and_while_one_is_sent(pair: Pair) -> None:
    a, b = pair.a, pair.b
    app = a.add()
    b.add()
    pair.connect()
    a.runtime.channel_busy(True, a.runtime.now())
    a.apps.send(app, "waits", B, b"x")
    a.apps.turn(app, False)
    assert a.outcomes() == [("waits", "not_sent", "app_off")]
    a.runtime.channel_busy(False, a.runtime.now())
    pair.run(60)
    a.apps.turn(app, True)
    a.apps.send(app, "long", B, bytes(RECORD_MAX))
    for _ in range(120):
        pair.run(0.5)
        if 0x31 in sent_types(pair.sim, A):  # its first part is on the air
            break
    a.apps.turn(app, False)
    pair.run(60)
    assert a.outcomes()[-1] == ("long", "delivery_unknown", None)
    assert b.got() == []


def test_the_session_ends_before_the_channel_is_open(pair: Pair) -> None:
    a = pair.a
    app = a.add()
    pair.b.add()
    key = pair.connect()
    a.runtime.channel_busy(True, a.runtime.now())
    a.apps.send(app, "k", B, b"x")
    a.runtime.leave(key)
    pair.run(1)
    assert a.outcomes() == [("k", "not_sent", "session_ended")]


def test_a_record_waits_while_the_link_recovers(pair: Pair) -> None:
    a, b = pair.a, pair.b
    app = a.add()
    b.add()
    key = pair.connect()
    a.station.port.drop_rx = b.station.port.drop_rx = lambda f: True
    for _ in range(120):
        pair.run(5)
        if a.runtime.sessions[key].state.phase is Phase.LINK_RECOVERY:
            break
    sent, _ = a.apps.send(app, "k", B, b"after the fade")
    assert sent.state == "queued"
    a.station.port.drop_rx = b.station.port.drop_rx = None
    pair.run(180)
    assert a.outcomes() == [("k", "accepted", None)]
    assert b.got() == [(A, b"after the fade")]


@pytest.mark.parametrize("why", ["full of records", "full of bytes", "the disk"])
def test_a_record_that_cannot_be_kept_is_refused(
    pair: Pair, why: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = pair.a, pair.b
    app = a.add()
    b.add()
    pair.connect()
    if why == "full of records":
        monkeypatch.setattr(store_module, "APP_RECORDS", 1)
    elif why == "full of bytes":
        monkeypatch.setattr(store_module, "APP_BYTES", 15)
    a.apps.send(app, "k1", B, b"ten bytes.")
    pair.run(60)
    if why == "the disk":

        def fails(*args: object) -> None:
            raise StoreFailed("disk I/O error")

        monkeypatch.setattr(b.store, "app_keep", fails)
    a.apps.send(app, "k2", B, b"ten bytes!")
    pair.run(60)
    assert a.outcomes() == [("k1", "accepted", None), ("k2", "rejected", "0x84")]
    assert b.got() == [(A, b"ten bytes.")]


def test_after_a_restart(pair: Pair) -> None:
    a = pair.a
    app = a.add()
    off = a.add(on=False, profile="0xB002", identity="00000000000000bb")
    for key, state in (("waited", "queued"), ("on the air", "sending"), ("done", "accepted")):
        a.store.app_send_once(app, key, B, b"")
        a.store.app_sent_move(a.store.app_sent(app)[0].id, state, None)
    a.store.set_app_settings(app, "mine")
    again = Station(Simulation(6), A, a.path)
    assert [(x.id, x.on) for x in again.apps.all()] == [(app, True), (off, False)]
    assert again.outcomes() == [
        ("waited", "not_sent", "restart"),
        ("on the air", "delivery_unknown", "restart"),
        ("done", "accepted", None),
    ]
    assert again.store.app_settings(app) == "mine"
    assert ProfileRef(0x9A41, 1) in {s.app for s in again.runtime.apps}
    assert ProfileRef(0xB002, 1) not in {s.app for s in again.runtime.apps}
    again.store.close()


def test_a_file_never_replaces_an_app_by_itself(pair: Pair) -> None:
    a = pair.a
    app = a.add()
    a.store.set_app_settings(app, "mine")

    def refused(update: bool = False, **changes: Any) -> str:
        with pytest.raises(AppRefused) as e:
            a.apps.add(read_app(page(**changes)), update)
        return e.value.code

    assert refused(release="1.1") == "is_an_update"
    assert refused(identity="00000000000000aa") == "number_in_use"
    assert refused(True, identity="00000000000000aa") == "number_in_use"
    assert refused(True, profile="0x0100") == "not_registered"
    updated = a.apps.add(read_app(page(release="1.1")), update=True)
    assert (updated.id, updated.release, updated.on) == (app, "1.1", True)
    assert a.store.app_settings(app) == "mine"
    # Another format of the data: only when no record waits that the new release might not know.
    a.store.app_keep(app, B, b"old format", None)
    assert refused(True, version=2) == "records_waiting"
    a.store.app_finished(app, None)
    a.apps.add(read_app(page(version=2)), update=True)
    assert {s.app for s in a.runtime.apps if s.app.profile_id == 0x9A41} == {ProfileRef(0x9A41, 2)}


def test_removing_an_app(pair: Pair) -> None:
    a = pair.a
    app = a.add()
    a.store.app_keep(app, B, b"unread", None)
    a.store.app_send_once(app, "k", B, b"")
    with pytest.raises(AppRefused, match="records_waiting"):
        a.apps.remove(app)
    a.apps.remove(app, with_records=True)
    assert a.apps.all() == [] and a.got(app) == [] and a.store.app_sent(app) == []
    assert ProfileRef(0x9A41, 1) not in {s.app for s in a.runtime.apps}
    assert a.add() == app + 1  # a number of the store is not used again


def test_old_outcomes_make_room(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store_module, "APP_SENT", 3)
    with Store(tmp_path / "s.sqlite3") as store:
        app = store.app_add(read_app(page()))
        first, _ = store.app_send_once(app, "k0", B, b"")  # stays under way
        for n in range(1, 6):
            sent, new = store.app_send_once(app, f"k{n}", B, b"")
            assert new
            store.app_sent_move(sent.id, "accepted", None)
        kept = [s.key for s in store.app_sent(app, 100)]
        assert kept == ["k5", "k4", "k3", "k0"]


# ------------------------------------------------------------- the endpoints


class Api(Pair):
    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path)
        a = self.a
        cfg = GatewayConfig(A, RadioConfig("sim"), a.path)
        self.bus = EventBus()
        self.bus.attach(a.runtime, a.im, apps=a.apps)
        self.gw = Gateway(cfg, a.runtime, a.store, a.im, events=self.bus, apps=a.apps)
        self.http = TestClient(create_app(self.gw))
        self.headers = {}
        for role in ("viewer", "user", "operator"):
            token = new_token()
            a.store.client_add(role, role, token_hash(token), None)
            self.headers[role] = {"Authorization": f"Bearer {token}"}

    def ask(self, method: str, path: str, role: str = "operator", **kw: Any) -> Any:
        headers = {**self.headers[role], **kw.pop("headers", {})}
        return self.http.request(method, f"/api/v1/apps{path}", headers=headers, **kw)


@pytest.fixture
def api(tmp_path: Path):  # type: ignore[no-untyped-def]
    p = Api(tmp_path)
    yield p
    p.a.store.close()
    p.b.store.close()


ENDPOINTS = [
    ("GET", "", "user"),
    ("POST", "", "operator"),
    ("PATCH", "/1", "operator"),
    ("POST", "/1/more", "operator"),
    ("PUT", "/1/looks", "operator"),
    ("POST", "/1/update", "operator"),
    ("DELETE", "/1", "operator"),
    ("GET", "/1/records", "user"),
    ("DELETE", "/1/records", "operator"),
    ("DELETE", "/1/records/1", "user"),
    ("POST", "/1/records", "user"),
    ("GET", "/1/sent", "user"),
    ("DELETE", "/1/sent", "user"),
    ("GET", "/1/estimate", "user"),
    ("POST", "/1/transfer", "operator"),
    ("DELETE", "/1/transfer", "user"),
    ("GET", "/1/items", "user"),
    ("GET", "/1/items/a", "user"),
    ("PUT", "/1/items/a", "user"),
    ("DELETE", "/1/items/a", "user"),
    ("GET", "/1/settings", "user"),
    ("PUT", "/1/settings", "user"),
]


def test_who_may_do_what(api: Api) -> None:
    below = {"user": "viewer", "operator": "user"}
    for method, path, needed in ENDPOINTS:
        assert api.http.request(method, f"/api/v1/apps{path}").status_code == 401
        assert api.ask(method, path, below[needed]).status_code == 403, (method, path)
        assert api.ask(method, path, needed).status_code not in (401, 403), (method, path)


def test_a_gateway_without_apps(api: Api) -> None:
    # A station without a modem.
    api.gw.apps = None
    for method, path, body in (
        ("GET", "", {}),
        ("POST", "", {"content": page()}),
        ("PATCH", "/1", {"json": {"on": True}}),
    ):
        r = api.ask(method, path, **body)
        assert (r.status_code, r.json()["detail"]) == (503, "no_apps")


def test_an_apps_life_over_the_endpoints(api: Api) -> None:
    r = api.ask("POST", "", content=page())
    assert r.status_code == 201
    assert r.json() == {
        "id": 1,
        "name": "Weather report",
        "release": "1.0",
        "author": "SV1TEU",
        "licence": "AGPL-3.0-or-later",
        "profile": "0x9A41",
        "version": 1,
        "identity": "5f3c0a9be1d27488",
        "on": False,
        "ours": False,
        "registered": False,
        "records": 0,
        "records_bytes": 0,
        "transfer": None,
        "nearly_full": False,
        "air_left_s": 300,
        "goes_on_in_s": None,
        "server": None,
        "looks": False,
        "newer": None,
    }
    again = api.ask("POST", "", content=page())
    assert (again.status_code, again.json()["detail"]) == (409, "is_an_update")
    update = api.ask("POST", "?update=true", content=page(release="1.1"))
    assert (update.status_code, update.json()["release"]) == (200, "1.1")
    bad = api.ask("POST", "", content=b"<p>no app")
    assert bad.status_code == 422 and "one block" in bad.json()["detail"]
    assert api.ask("PATCH", "/1", json={"on": True}).json()["on"] is True
    assert api.ask("PATCH", "/2", json={"on": True}).status_code == 404
    assert api.ask("PUT", "/1/settings", json={"settings": '{"a": 1}'}).status_code == 204
    assert api.ask("GET", "/1/settings").json() == {"settings": '{"a": 1}'}
    assert api.ask("PUT", "/1/settings", json={"settings": "é" * 20_000}).status_code == 422
    api.a.store.app_keep(1, B, b"\x00\xff", 1_700_000_000)
    assert api.ask("GET", "").json()[0]["records_bytes"] == 2
    refused = api.ask("DELETE", "/1")
    assert (refused.status_code, refused.json()["detail"]) == (409, "records_waiting")
    assert api.ask("DELETE", "/1?with_records=true").status_code == 204
    assert api.ask("GET", "").json() == []


def test_records_over_the_endpoints(api: Api) -> None:
    api.a.add()
    api.b.add()

    def send(key: str | None = "k", role: str = "user", **body: Any) -> Any:
        body = {"to": B, "data": base64.b64encode(b"21.5 C").decode(), **body}
        headers = {} if key is None else {"Idempotency-Key": key}
        return api.ask("POST", "/1/records", role, json=body, headers=headers)

    assert send().json()["detail"] == "no_session"
    api.connect()
    assert send(None).status_code == 400
    assert send(data="not base64!").status_code == 422
    assert send(to="bad call").status_code == 422
    first = send()
    assert first.status_code == 202
    assert first.json() == {"id": 1, "key": "k", "to": B, "state": "queued", "reason": None}
    api.run(60)
    again = send()
    assert (again.status_code, again.json()["state"]) == (200, "accepted")
    other = send(data="AAAA")
    assert (other.status_code, other.json()["detail"]) == (409, "key_used")
    assert [s["state"] for s in api.ask("GET", "/1/sent").json()] == ["accepted"]
    assert api.b.got() == [(A, b"21.5 C")]  # once
    api.b.apps.send(1, "k", A, bytes(range(256)))
    api.run(60)
    got = api.ask("GET", "/1/records", "user").json()
    assert got["more"] is False
    [record] = got["records"]
    assert (record["from"], base64.b64decode(record["data"])) == (B, bytes(range(256)))
    assert api.ask("GET", f"/1/records?after={record['id']}").json()["records"] == []
    for _ in range(2):
        assert api.ask("DELETE", f"/1/records/{record['id']}", "user").status_code == 204
    assert api.ask("GET", "/1/records").json()["records"] == []
    told = [e.type for e in api.bus.kept if e.type.startswith("app.")]
    assert [t for i, t in enumerate(told) if t != "app.changed" or i == 0] == [
        "app.changed",
        "app.result",
        "app.record",
    ]
    events = [e for e in api.bus.kept if e.type.startswith("app.")]
    assert not events[0].visible_to(_client("viewer")) and events[0].visible_to(_client("user"))


def _client(role: str) -> Any:
    from pyrsos.gateway.api.auth import Client

    return Client(1, role, role)


def test_many_records_come_in_pages(api: Api) -> None:
    app = api.a.add()
    for n in range(150):
        api.a.store.app_keep(app, B, bytes([n]), None)
    first = api.ask("GET", "/1/records").json()
    assert len(first["records"]) == 100 and first["more"] is True
    rest = api.ask("GET", f"/1/records?after={first['records'][-1]['id']}").json()
    assert len(rest["records"]) == 50 and rest["more"] is False
    assert api.ask("DELETE", "/1/records").status_code == 204
    assert api.ask("GET", "/1/records").json()["records"] == []


def test_only_a_file_may_be_large(api: Api) -> None:
    large = page() + b" " * 500_000
    assert api.ask("POST", "", content=large).status_code == 201
    assert api.ask("POST", "", content=large + b" " * FILE_MAX).status_code == 413
    settings = json.dumps({"settings": "x" * 70_000}).encode()
    assert api.ask("PUT", "/1/settings", content=settings).status_code == 413


def test_numbers_and_text_that_no_store_holds(api: Api) -> None:
    api.a.add()
    assert api.ask("DELETE", f"/1/records/{2**70}").status_code == 422
    assert api.ask("GET", f"/{2**70}/records").status_code == 422
    lone = b'{"settings": "\\ud800"}'
    assert api.ask("PUT", "/1/settings", content=lone).status_code == 422


def test_the_store_of_an_earlier_release_gets_the_tables(tmp_path: Path) -> None:
    path = tmp_path / "old.sqlite3"
    Store(path).close()
    db = sqlite3.connect(path)
    for table in (
        "untested_system",
        "app_item",
        "callsign_parts",
        "place",
        "moves",
        "app_air",
        "app_sent",
        "app_record",
        "app",
    ):
        db.execute(f"DROP TABLE {table}")
    db.execute("PRAGMA user_version = 16")
    db.commit()
    db.close()
    with Store(path) as store:
        assert store.apps() == [] == store.app_air() and store.version == 25


# -------------------------------------------------------------------- the box


def scripts_that_run(html: str, policy: str) -> list[str]:
    """The scripts of a page that its policy lets run, as a browser decides it."""
    found = re.findall(r"<script[^>]*>(.*?)</script", html, flags=re.S | re.I)
    allowed = re.findall(r"'sha256-([^']+)'", policy)
    digests = [base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() for s in found]
    return [s for s, digest in zip(found, digests, strict=True) if digest in allowed]


def test_every_script_of_an_app_starts_without_webrtc() -> None:
    html, policy = boxed(
        "<!doctype html>\r\n<!-- a <script> that is none -->"
        '<script type="application/json" id="pyrsos-app">{"a": 1}</script>'
        "<script>one();\r\n</script><SCRIPT type='module' data-x='>'>two()</SCRIPT >"
        "<p title='<script>'>three</p><script>one();\n</script>"
    )
    assert '<script type="application/json" id="pyrsos-app">{"a": 1}</script>' in html
    assert f"<script>{NO_WEBRTC}one();\n</script>" in html
    assert f"data-x='>'>{NO_WEBRTC}two()</SCRIPT >" in html
    assert all(s.startswith(NO_WEBRTC) for s in scripts_that_run(html, policy))
    assert "unsafe" not in policy.split("script-src")[1].split(";")[0] and "\r" not in html
    for rule in ("sandbox allow-scripts;", "default-src 'none';", "frame-ancestors 'self'"):
        assert rule in policy


@pytest.mark.parametrize(
    "text",
    [
        "<p>nothing runs</p>",
        "<script>never closed",
        "<script never closed",
        "<!-- <script>x()</script>",
        "<script data-x='application/json'>x()</script>",
        "<script>x()</scriptx>",
        "<" * 200_000 + "<script '" * 50_000,
    ],
)
def test_a_page_read_otherwise_runs_nothing_unprepared(text: str) -> None:
    html, policy = boxed(text)
    assert all(s.startswith(NO_WEBRTC) for s in scripts_that_run(html, policy))


def test_an_app_is_opened_by_an_address_that_is_good_once(api: Api) -> None:
    api.a.add()
    assert api.ask("POST", "/1/open", "viewer").status_code == 403
    assert api.ask("POST", "/7/open").status_code == 404
    path = api.ask("POST", "/1/open", "user").json()["path"]
    served = api.http.get(path)  # without a token, as a frame asks
    assert served.status_code == 200 and "Καιρός" in served.text
    assert served.headers["content-security-policy"].startswith("sandbox allow-scripts;")
    assert served.headers["cache-control"] == "no-store"
    assert api.http.get(path).status_code == 404
    late = api.ask("POST", "/1/open").json()["path"]
    api.run(61)
    assert api.http.get(late).status_code == 404 == api.http.get("/apps/guess").status_code


def test_a_store_that_is_nearly_full_says_so(api: Api) -> None:
    app = api.a.add()
    for n in range(799):
        api.a.store.app_keep(app, B, bytes([n % 256]), None)
    assert api.ask("GET", "").json()[0]["nearly_full"] is False
    api.a.store.app_keep(app, B, b"x", None)
    assert api.ask("GET", "").json()[0]["nearly_full"] is True


def test_an_operator_allows_an_app_more_time(api: Api) -> None:
    api.a.add()
    api.b.add()
    api.connect()
    api.a.apps.airtime.add(1, 290_500)
    assert api.ask("GET", "").json()[0]["air_left_s"] == 9
    api.a.apps.send(1, "k", B, bytes(1_000))
    api.run(20)
    [app] = api.ask("GET", "").json()
    assert 3_500 < app["goes_on_in_s"] <= 3_600
    more = api.ask("POST", "/1/more").json()
    assert more["air_left_s"] >= 308 and more["goes_on_in_s"] is None
    api.run(60)
    assert api.ask("GET", "/1/sent").json()[0]["state"] == "accepted"


# ---------------------------------------------------- what an app may ask besides (0176)


def on_the_air(pair: Pair) -> None:
    for _ in range(240):
        pair.run(0.5)
        if 0x31 in sent_types(pair.sim, A):  # the first part of a longer record
            return
    raise AssertionError("nothing was sent")


def test_a_record_is_withdrawn_by_its_app(pair: Pair) -> None:
    a, b = pair.a, pair.b
    app = a.add()
    b.add()
    pair.connect()
    a.apps.send(app, "first", B, b"opens the channel")
    pair.run(60)
    a.runtime.channel_busy(True, a.runtime.now())
    a.apps.send(app, "waits", B, bytes(RECORD_MAX))
    a.runtime.channel_busy(False, a.runtime.now())
    on_the_air(pair)
    a.apps.airtime.add(app, 250_000)
    a.apps.send(app, "behind", B, bytes(RECORD_MAX))  # no time on the air for it
    a.apps.send(app, "last", B, b"goes")
    assert a.apps.cancel(app, "behind")[4:] == ("not_sent", "cancelled")
    assert a.apps.cancel(app, "waits").state == "sending"  # its outcome follows
    a.apps.cancel(app, "waits")  # said twice
    pair.run(120)
    assert a.outcomes()[1:] == [
        ("waits", "rejected", "cancelled"),
        ("behind", "not_sent", "cancelled"),
        ("last", "accepted", None),
    ]
    assert [d for _, d in b.got()] == [b"opens the channel", b"goes"]
    assert a.apps.cancel(app, "last").state == "accepted"  # it is over
    with pytest.raises(AppRefused, match="no_such_record"):
        a.apps.cancel(app, "never")


def test_the_estimate_is_what_a_record_takes(pair: Pair) -> None:
    a = pair.a
    app = a.add()
    pair.b.add()
    with pytest.raises(AppRefused, match="no_session"):
        a.apps.estimate(app, B, 100)
    pair.connect()
    for size, piece in ((0, 1), (TRANSFER_MAX + 1, 1), (1, 0), (1, RECORD_MAX + 1)):
        with pytest.raises(AppRefused, match="record_size"):
            a.apps.estimate(app, B, size, piece)
    two = a.apps.estimate(app, B, 3_000, 2_000).ms
    assert two == a.apps.estimate(app, B, 2_000).ms + a.apps.estimate(app, B, 1_000).ms
    a.apps.send(app, "first", B, b"opens the channel")
    pair.run(60)
    ms, fits, _ = a.apps.estimate(app, B, 2_000)
    before = a.apps.airtime.left_ms(app)
    a.apps.send(app, "k", B, bytes(2_000))
    pair.run(120)
    assert a.outcomes()[-1] == ("k", "accepted", None)
    assert fits and abs(before - a.apps.airtime.left_ms(app) - ms) <= 1
    a.apps.airtime.add(app, a.apps.airtime.left_ms(app) - ms - 5)
    assert a.apps.estimate(app, B, 2_000)[:2] == (ms, True)
    a.runtime.channel_busy(True, a.runtime.now())
    a.apps.send(app, "one more", B, b"x")
    assert a.apps.estimate(app, B, 2_000)[:2] == (ms, False)  # what goes before it counts
    a.apps.turn(app, False)
    with pytest.raises(AppRefused, match="app_off"):
        a.apps.estimate(app, B, 100)


def test_an_app_is_told_how_far_a_record_is(pair: Pair) -> None:
    a = pair.a
    app = a.add()
    pair.b.add()
    pair.connect()
    a.apps.send(app, "short", B, b"x")
    a.apps.send(app, "long", B, bytes(RECORD_MAX))
    pair.run(180)
    assert [s for _, s, _ in a.outcomes()] == ["accepted"] * 2
    told = [d for k, d in a.told if k == "progress"]
    assert told and all((d["app"], d["key"]) == (app, "long") for d in told)
    held = [d["held"] for d in told]
    assert held == sorted(set(held)) and held[0] > 0 and held[-1] <= told[0]["parts"]


def test_an_app_keeps_things_under_names(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    app = api.a.add()

    def keep(name: str, data: bytes) -> Any:
        body = {"data": base64.b64encode(data).decode()}
        r = api.ask("PUT", f"/{app}/items/{name}", json=body)
        return r.status_code if r.status_code == 204 else r.json()["detail"]

    assert api.ask("GET", f"/{app}/items/form.1").status_code == 404
    assert keep("form.1", b"\x00\xff") == 204 == keep("b", b"")
    assert keep("form.1", bytes(48_000)) == 204
    assert keep("form.1", bytes(48_001)) == "too_large"
    assert keep("-x", b"") == keep("x%20y", b"") == keep("x" * 101, b"") == "item_name"
    assert api.ask("PUT", f"/{app}/items/x", json={"data": "?"}).status_code == 422
    assert api.ask("GET", f"/{app}/items").json() == [
        {"name": "b", "bytes": 0},
        {"name": "form.1", "bytes": 48_000},
    ]
    got = api.ask("GET", f"/{app}/items/form.1").json()["data"]
    assert base64.b64decode(got) == bytes(48_000)
    monkeypatch.setattr(store_module, "APP_ITEMS_BYTES", 48_010)
    assert keep("c", bytes(11)) == "no_room" and keep("c", bytes(10)) == 204
    assert keep("form.1", bytes(48_000)) == 204  # it takes its own place
    monkeypatch.setattr(store_module, "APP_ITEMS", 3)
    assert keep("d", b"") == "no_room"
    for _ in range(2):
        assert api.ask("DELETE", f"/{app}/items/c").status_code == 204
    # An update keeps them, and they go with the app.
    api.a.apps.add(read_app(page(release="1.1")), update=True)
    assert len(api.ask("GET", f"/{app}/items").json()) == 2
    api.a.apps.remove(app)
    assert api.a.store.app_items(app) == []


def test_estimate_and_withdrawal_over_the_endpoints(api: Api) -> None:
    app = api.a.add()
    api.b.add()
    api.connect()
    r = api.ask("GET", f"/{app}/estimate?to={B}&size=1000")
    assert r.json()["fits"] is True and 5 < r.json()["seconds"] < 60
    assert api.ask("GET", f"/{app}/estimate?to=Q9ZZ&size=1000").json()["detail"] == "no_session"
    api.a.runtime.channel_busy(True, api.a.runtime.now())
    api.a.apps.send(app, "k", B, b"x")
    r = api.ask("DELETE", f"/{app}/sent", headers={"Idempotency-Key": "k"})
    assert (r.json()["state"], r.json()["reason"]) == ("not_sent", "cancelled")
    r = api.ask("DELETE", f"/{app}/sent", headers={"Idempotency-Key": "other"})
    assert (r.status_code, r.json()["detail"]) == (404, "no_such_record")


# ------------------------------------------------------------ a transfer (0177)


def test_the_operator_approves_more_than_an_app_may_use(pair: Pair) -> None:
    a, b = pair.a, pair.b
    app = a.add()
    b.add()
    pair.connect()
    a.apps.airtime.add(app, 300_000)  # it has used its 5 minutes
    place: list[int | None] = [14_113_000]
    a.apps.place_hz = lambda: place[0]

    def approve(away: bool = False) -> int:
        return a.apps.approve(app, B, 20_000, RECORD_MAX, away)

    for hz, why in ((14_113_000, "calling_frequency"), (14_115_900, "calling_frequency")):
        place[0] = hz
        with pytest.raises(AppRefused, match=why):
            approve(away=True)
    place[0] = None
    with pytest.raises(AppRefused, match="frequency_not_known"):
        approve()
    assert a.apps.transfer(app) is None and approve(away=True) > 0
    place[0] = 14_116_000
    ms = approve()
    assert a.apps.estimate(app, B, 20_000) == (ms, False, False)
    for n in range(5):
        a.apps.send(app, f"k{n}", B, bytes([n]) * RECORD_MAX)
    pair.run(1_500)
    assert [s for _, s, _ in a.outcomes()] == ["accepted"] * 5
    assert [len(d) for _, d in b.got()] == [RECORD_MAX] * 5
    assert a.apps.airtime.left_ms(app) == 0  # its own time is as it was
    transfer = a.apps.transfer(app)
    assert transfer is not None and transfer.left_ms >= ms * 0.4
    a.apps.end_transfer(app)
    a.apps.end_transfer(app)
    a.apps.send(app, "after", B, b"x")
    pair.run(60)
    assert a.outcomes()[-1] == ("after", "queued", None)  # the 5 minutes hold again


def test_a_transfer_does_not_pay_for_what_goes_to_another_station(pair: Pair) -> None:
    a = pair.a
    c = Station(pair.sim, C, pair.a.path.with_name("c.sqlite3"))
    app = a.add()
    pair.b.add()
    c.add()
    pair.connect()
    pair.run(130)
    other = pair.connect(C, c)
    a.apps.place_hz = lambda: 14_116_000
    a.apps.approve(app, B, 20_000, RECORD_MAX, False)
    transfer = a.apps.transfer(app)
    assert transfer is not None and transfer.session != other
    before, own = transfer.left_ms, a.apps.airtime.left_ms(app)
    a.apps.send(app, "c0", C, bytes(1_000))
    pair.run(300)
    assert a.outcomes() == [("c0", "accepted", None)]
    assert transfer.left_ms == before and a.apps.airtime.left_ms(app) < own - 5_000
    own = a.apps.airtime.left_ms(app)
    a.apps.send(app, "b0", B, bytes(1_000))
    pair.run(300)
    assert a.outcomes()[-1] == ("b0", "accepted", None)
    assert transfer.left_ms < before - 5_000 and a.apps.airtime.left_ms(app) == own
    # Its own 5 minutes still end for the other station, and the transfer goes on.
    a.apps.airtime.add(app, own)
    a.apps.send(app, "c1", C, b"x")
    a.apps.send(app, "b1", B, b"x")
    pair.run(120)
    assert a.outcomes()[-2:] == [("c1", "queued", None), ("b1", "accepted", None)]
    c.store.close()


def test_a_transfer_ends_on_a_calling_frequency_and_with_its_time(pair: Pair) -> None:
    a = pair.a
    app = a.add()
    pair.b.add()
    key = pair.connect()
    place = [14_116_000]
    a.apps.place_hz = lambda: place[0]
    a.apps.send(app, "first", B, b"opens the channel")
    pair.run(60)
    for change in ("place", "time", "session"):
        a.apps.approve(app, B, 4_000, RECORD_MAX, False)
        a.runtime.channel_busy(True, a.runtime.now())
        for n in range(3):
            a.apps.send(app, f"{change}{n}", B, bytes(RECORD_MAX))
        transfer = a.apps.transfer(app)
        assert transfer is not None
        if change == "place":
            place[0] = 14_113_000
        elif change == "time":
            transfer.left_ms = 0
        else:
            a.runtime.leave(key)
        a.runtime.channel_busy(False, a.runtime.now())
        pair.run(240)
        why = {"place": "calling_frequency", "time": "transfer_over", "session": "session_ended"}
        assert a.outcomes()[-1] == (f"{change}2", "not_sent", why[change])
        assert a.apps.transfer(app) is None
        place[0] = 14_116_000


@pytest.mark.parametrize("rest", [True, False])
def test_the_radio_rests_in_a_long_transfer_unless_told_not_to(pair: Pair, rest: bool) -> None:
    a = pair.a
    app = a.add()
    pair.b.add()
    pair.connect()
    a.apps.place_hz = lambda: 14_116_000
    a.apps.approve(app, B, 40_000, RECORD_MAX, False, rest)
    transfer = a.apps.transfer(app)
    assert transfer is not None
    transfer.work_ms = 1
    a.apps.send(app, "k0", B, b"x")
    for _ in range(600):
        pair.run(0.5)
        if a.outcomes()[0][1] == "accepted":
            break
    a.apps.send(app, "k1", B, b"x")
    if not rest:
        pair.run(30)
        assert a.outcomes()[1][1] == "accepted"
        return
    waits = a.apps.goes_on_in_ms(app)
    assert waits is not None and 0 < waits <= REST_MS and 0 < transfer.work_ms <= WORK_MS
    assert a.outcomes()[1][1] == "queued"
    pair.run(REST_MS / 1_000 + 30)
    assert a.outcomes()[1][1] == "accepted" and a.apps.goes_on_in_ms(app) is None


def test_a_transfer_over_the_endpoints(api: Api) -> None:
    app = api.a.add()
    api.b.add()
    api.connect()
    body = {"to": B, "size": 9_000, "piece": 4_000}
    r = api.ask("POST", f"/{app}/transfer", json=body)
    assert (r.status_code, r.json()["detail"]) == (409, "frequency_not_known")
    r = api.ask("GET", f"/{app}/estimate?to={B}&size=9000&piece=4000")
    assert r.json()["calling"] is None
    seconds = r.json()["seconds"]
    r = api.ask("POST", f"/{app}/transfer", json={**body, "away": True})
    assert r.json() == {"seconds": seconds}
    told = api.ask("GET", "").json()[0]["transfer"]
    assert told["to"] == B and told["left_s"] >= seconds
    for _ in range(2):
        assert api.ask("DELETE", f"/{app}/transfer").status_code == 204
    assert api.ask("GET", "").json()[0]["transfer"] is None


def test_on_a_calling_frequency_an_app_sends_nothing(pair: Pair) -> None:
    a, b = pair.a, pair.b
    forms = {"profile": "0x0102", "identity": REGISTERED[AppProfileId.EMCOMM_FORMS].hex()}
    other = a.add()
    urgent = a.add(name="EmComm Forms", **forms)
    b.add()
    b.add(name="EmComm Forms", **forms)
    pair.connect()
    place = [14_113_000]
    a.apps.place_hz = lambda: place[0]
    with pytest.raises(AppRefused, match="calling_frequency"):
        a.apps.send(other, "k0", B, b"x")
    a.apps.send(urgent, "help", B, b"x")
    place[0] = 14_116_000
    a.runtime.channel_busy(True, a.runtime.now())
    a.apps.send(other, "k1", B, b"x")
    place[0] = 14_113_000  # back before it left
    a.runtime.channel_busy(False, a.runtime.now())
    pair.run(120)
    assert a.outcomes(urgent) == [("help", "accepted", None)]
    assert a.outcomes(other) == [("k1", "not_sent", "calling_frequency")]
    place[0] = 14_116_000
    a.apps.send(other, "k2", B, b"x")
    pair.run(60)
    assert a.outcomes(other)[-1] == ("k2", "accepted", None)
