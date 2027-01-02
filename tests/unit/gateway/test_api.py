# SPDX-License-Identifier: AGPL-3.0-or-later
"""The gateway's REST API: tokens and roles, idempotency, rate limits (spec 13.2;
decision 0054; T5.5)."""

import asyncio
import logging
import random
import sqlite3
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from pyrsos.gateway.api.app import Dial, Gateway, create_app
from pyrsos.gateway.api.auth import Client, new_token, token_hash
from pyrsos.gateway.config import ApiConfig, GatewayConfig, RadioConfig
from pyrsos.gateway.devices import DeviceRef
from pyrsos.gateway.im import ImService
from pyrsos.gateway.levels import Heard, Levels, Mixers, NoCard
from pyrsos.gateway.radio.discovery import (
    Discovery,
    RadioCandidate,
    SerialPort,
    SoundCard,
    UsbDevice,
)
from pyrsos.gateway.store import Store
from pyrsos.gateway.tokens import main as tokens
from pyrsos.gateway.txcontrol import TxDenied
from pyrsos.sim import Simulation
from tests.conformance.test_conformance_im import config
from tests.sim.test_runtime_in_simulation import A, B
from tests.sim_runtime import runtime_station

ROUTES = [
    ("GET", "/api/v1/status"),
    ("GET", "/api/v1/radio"),
    ("GET", "/api/v1/radio/profiles"),
    ("GET", "/api/v1/radio/devices"),
    ("GET", "/api/v1/stations"),
    ("GET", "/api/v1/sessions"),
    ("POST", "/api/v1/sessions"),
    ("DELETE", "/api/v1/sessions/1"),
    ("POST", "/api/v1/sessions/1/accept"),
    ("GET", "/api/v1/calls"),
    ("POST", "/api/v1/calls"),
    ("DELETE", "/api/v1/calls/missed/SV1TEU/P"),
    ("POST", "/api/v1/sessions/1/send-anyway"),
    ("POST", "/api/v1/sessions/1/move"),
    ("POST", "/api/v1/sessions/1/move-answer"),
    ("GET", "/api/v1/moves"),
    ("POST", "/api/v1/beacon/place"),
    ("POST", "/api/v1/moves"),
    ("GET", "/api/v1/messages"),
    ("POST", "/api/v1/messages"),
    ("POST", "/api/v1/radio/tune"),
    ("POST", "/api/v1/radio/stop"),
    ("POST", "/api/v1/radio/pause"),
    ("GET", "/api/v1/levels"),
    ("POST", "/api/v1/levels"),
    ("POST", "/api/v1/levels/test"),
    ("POST", "/api/v1/levels/check"),
    ("GET", "/api/v1/im/frequencies"),
    ("POST", "/api/v1/radio/continue"),
    ("POST", "/api/v1/radio/recover"),
    ("GET", "/api/v1/newer"),
    ("POST", "/api/v1/newer"),
    ("POST", "/api/v1/newer/daily"),
]


class Api:
    def __init__(self, tmp_path: Path, api: ApiConfig | None = None) -> None:
        self.sim = Simulation(91)
        self.station = runtime_station(self.sim, config(A))
        self.store = Store(tmp_path / "a.sqlite3")
        self.im = ImService(self.station.runtime, self.store, randbits=random.Random(1).getrandbits)
        cfg = GatewayConfig(A, RadioConfig("sim"), tmp_path / "a.sqlite3", api=api or ApiConfig())
        self.gw = Gateway(cfg, self.station.runtime, self.store, self.im, "0.0.1", "abc")
        self.http = TestClient(create_app(self.gw))
        self.tokens = {r: self.issue(r) for r in ("viewer", "user", "operator")}

    def issue(self, role: str, name: str | None = None) -> str:
        token = new_token()
        self.store.client_add(name or role, role, token_hash(token), None)
        return token

    def h(self, role: str, key: str | None = None) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self.tokens[role]}"}
        if key is not None:
            headers["Idempotency-Key"] = key
        return headers


@pytest.fixture
def api(tmp_path: Path):  # type: ignore[no-untyped-def]
    a = Api(tmp_path)
    yield a
    a.store.close()


def test_every_endpoint_needs_a_valid_token(api: Api) -> None:
    for method, path in ROUTES:
        for headers in ({}, {"Authorization": "Bearer pyr_wrong"}, {"Authorization": "Basic x"}):
            r = api.http.request(method, path, headers=headers, json={})
            assert r.status_code == 401, (method, path, headers)
            assert r.headers["WWW-Authenticate"] == "Bearer"
    api.store.client_revoke("viewer")
    assert api.http.get("/api/v1/status", headers=api.h("viewer")).status_code == 401


def test_roles(api: Api) -> None:
    viewer, user, operator = (api.h(r) for r in ("viewer", "user", "operator"))
    assert api.http.get("/api/v1/status", headers=viewer).json()["you"] == {
        "name": "viewer",
        "role": "viewer",
        "here": False,
    }
    assert api.http.get("/api/v1/messages", headers=viewer).status_code == 403
    assert api.http.post("/api/v1/sessions", headers=user, json={"peer": B}).status_code == 403
    assert api.http.post("/api/v1/sessions", headers=operator, json={"peer": B}).status_code == 201
    assert Client(1, "x", "operator").may("viewer") and not Client(1, "x", "viewer").may("user")


def test_state_endpoints(api: Api) -> None:
    viewer, operator = api.h("viewer"), api.h("operator")
    status = api.http.get("/api/v1/status", headers=viewer).json()
    assert (status["callsign"], status["version"], status["commit"], status["transmit"]) == (
        A,
        "0.0.1",
        "abc",
        "ok",
    )
    assert status["modem"] is True  # a station with a modem (decision 0089)
    assert status["radio"] == "sim"  # the page names itself for it (decision 0094)
    api.gw.inhibited = lambda: "ptt_stuck"
    assert api.http.get("/api/v1/radio", headers=viewer).json() == {
        "kind": "sim",
        "model": None,
        "name": None,
        "hamlib_model": None,
        "verified": None,
        "verified_by": [],
        "port": None,
        "serial_speed": None,
        "ptt": "cat",
        "audio": None,
        "audio_moved": None,
        "answers": None,  # a simulated station: no radio is watched
        "transmit": "ptt_stuck",
        "tuner": "none",
        "tune_w": None,
        "dial_hz": None,  # the radio's dial and where Pyrsos works (decision 0119)
        "works_on_hz": None,
        "paused": False,
        "paused_by_operator": False,
        "mode": None,
        "works_in": None,
        "mode_fits": True,
        "narrow_only": False,
        "session_hz": None,
    }
    assert api.http.get("/api/v1/stations", headers=viewer).json() == []
    key = api.http.post("/api/v1/sessions", headers=operator, json={"peer": B}).json()["id"]
    [session] = api.http.get("/api/v1/sessions", headers=viewer).json()
    assert (session["id"], session["peer"], session["responder"]) == (key, B, False)
    assert api.http.delete(f"/api/v1/sessions/{key}", headers=operator).status_code == 204
    assert api.http.delete("/api/v1/sessions/999", headers=operator).status_code == 404
    assert (
        api.http.post("/api/v1/sessions", headers=operator, json={"peer": "bad call"}).status_code
        == 422
    )


def test_sessions_refused_without_a_half_history(api: Api) -> None:
    api.gw.runtime.halves.blocked_until_ms = api.gw.runtime.now() + 3_600_000
    r = api.http.post("/api/v1/sessions", headers=api.h("operator"), json={"peer": B})
    assert r.status_code == 503 and int(r.headers["Retry-After"]) == 3600


def test_submissions_need_an_idempotency_key_and_honour_it(api: Api) -> None:
    body = {"to": B, "text": "ΓΕΙΑ 73"}
    assert api.http.post("/api/v1/messages", headers=api.h("user"), json=body).status_code == 400
    assert (
        api.http.post("/api/v1/messages", headers=api.h("user", "k" * 129), json=body).status_code
        == 400
    )
    first = api.http.post("/api/v1/messages", headers=api.h("user", "k1"), json=body)
    again = api.http.post("/api/v1/messages", headers=api.h("user", "k1"), json=body)
    assert (first.status_code, again.status_code) == (202, 200)
    assert first.json()["uid"] == again.json()["uid"] and first.json()["state"] == "queued"
    other = api.http.post(
        "/api/v1/messages", headers=api.h("user", "k1"), json={"to": B, "text": "else"}
    )
    assert other.status_code == 409
    by_operator = api.http.post("/api/v1/messages", headers=api.h("operator", "k1"), json=body)
    assert (
        by_operator.status_code == 202 and by_operator.json()["uid"] != first.json()["uid"]
    )  # keys are per client
    listing = api.http.get("/api/v1/messages", headers=api.h("user")).json()
    assert [m["text"] for m in listing["outbox"]] == ["ΓΕΙΑ 73", "ΓΕΙΑ 73"] and listing[
        "inbox"
    ] == []
    for bad in ({"to": "nope!", "text": "x"}, {"to": B, "text": ""}, {"to": B, "text": "x" * 4097}):
        assert (
            api.http.post(
                "/api/v1/messages", headers=api.h("user", str(len(str(bad)))), json=bad
            ).status_code
            == 422
        )


def test_rate_limit_and_queue_cap(tmp_path: Path) -> None:
    api = Api(tmp_path, ApiConfig(submissions_per_minute=3, max_queued=4))

    def send(n: int) -> Any:
        return api.http.post(
            "/api/v1/messages", headers=api.h("user", f"k{n}"), json={"to": B, "text": "x"}
        )

    assert [send(n).status_code for n in range(3)] == [202, 202, 202]
    limited = send(3)
    assert limited.status_code == 429 and 1 <= int(limited.headers["Retry-After"]) <= 60
    api.sim.run(until_ms=api.sim.now_ms + 60_000)
    assert send(4).status_code == 202
    capped = send(5)  # four open messages already
    assert capped.status_code == 429 and "waiting" in capped.json()["detail"]
    api.store.close()


def test_the_token_tool(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    station = tmp_path / "station.toml"
    station.write_text(
        f'[station]\ncallsign = "{A}"\n[radio]\nkind = "sim"\n[store]\npath = "a.sqlite3"\n'
    )
    assert tokens([str(station), "add", "browser", "user"]) == 0
    printed = capsys.readouterr()
    token = printed.out.strip()  # the token alone, for scripts
    assert token.startswith("pyr_") and "\n" not in token
    # What it is and how to use it, for the operator at the terminal.
    assert f"The sign-in token for browser (user) at {A}" in printed.err
    assert "Open http://127.0.0.1:8080/ in a browser on this machine." in printed.err
    assert "ssh -L 8080:127.0.0.1:8080" in printed.err
    assert f"tokens {station} revoke browser" in printed.err
    with Store(tmp_path / "a.sqlite3") as store:
        assert store.client_by_token(token_hash(token))[1:] == ("browser", "user")  # type: ignore[index]
    # A name in use: said so, with the way out, and nothing stored.
    assert tokens([str(station), "add", "browser", "operator"]) == 1
    printed = capsys.readouterr()
    assert printed.out == "" and "a sign-in named browser exists already" in printed.err
    assert tokens([str(station), "revoke", "browser"]) == 0
    assert "Revoked the sign-in token for browser." in capsys.readouterr().err
    with Store(tmp_path / "a.sqlite3") as store:
        assert store.client_by_token(token_hash(token)) is None
    # A name that was revoked can be used again, as the tool says.
    assert tokens([str(station), "add", "browser", "operator"]) == 0
    again = capsys.readouterr().out.strip()
    with Store(tmp_path / "a.sqlite3") as store:
        assert store.client_by_token(token_hash(again))[1:] == ("browser", "operator")  # type: ignore[index]
    assert tokens([str(station), "revoke", "nobody"]) == 1
    assert tokens([str(station), "add", "x", "root"]) == 2
    assert tokens([str(station)]) == 2


def test_the_token_tool_refuses_extra_words_and_a_broken_station_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    station = tmp_path / "station.toml"
    station.write_text(
        f'[station]\ncallsign = "{A}"\n[radio]\nkind = "sim"\n[store]\npath = "a.sqlite3"\n'
    )
    assert tokens([str(station), "add", "browser", "user"]) == 0
    capsys.readouterr()
    # An extra word is a mistake to show, not to ignore: nothing is revoked or added.
    assert tokens([str(station), "revoke", "browser", "now"]) == 2
    assert tokens([str(station), "add", "other", "user", "now"]) == 2
    assert "usage: tokens STATION_FILE" in capsys.readouterr().err
    with Store(tmp_path / "a.sqlite3") as store:
        assert store.client_by_name("browser") is not None
        assert store.client_by_name("other") is None
    # A missing or broken station file: one line saying so, no traceback.
    missing = tmp_path / "none.toml"
    assert tokens([str(missing), "add", "browser", "user"]) == 1
    err = capsys.readouterr().err
    assert err.startswith(f"tokens: {missing}:") and "Traceback" not in err
    station.write_text("[station\n")
    assert tokens([str(station), "revoke", "browser"]) == 1
    assert capsys.readouterr().err.startswith(f"tokens: {station}:")


def test_a_repeated_session_request_returns_the_session_it_opened(api: Api) -> None:
    operator = api.h("operator")
    first = api.http.post("/api/v1/sessions", headers=operator, json={"peer": B})
    again = api.http.post("/api/v1/sessions", headers=operator, json={"peer": B})
    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json()["id"] == again.json()["id"] and again.json()["state"] == "request_sent"
    assert len(api.gw.runtime.sessions) == 1  # no second attempt
    key = first.json()["id"]
    assert api.http.delete(f"/api/v1/sessions/{key}", headers=operator).status_code == 204
    assert (
        api.http.delete(f"/api/v1/sessions/{key}", headers=operator).status_code == 204
    )  # harmless
    assert api.gw.runtime.sessions[key].state.phase.value == "closed"
    third = api.http.post("/api/v1/sessions", headers=operator, json={"peer": B})
    assert third.status_code == 201 and third.json()["id"] != key  # closed: a new one


def test_a_station_neither_calls_itself_nor_writes_to_itself(api: Api) -> None:
    call = api.http.post("/api/v1/sessions", headers=api.h("operator"), json={"peer": A})
    message = api.http.post(
        "/api/v1/messages", headers=api.h("user", "k1"), json={"to": A, "text": "73"}
    )
    for refused in (call, message):
        assert refused.status_code == 422
        assert refused.json()["detail"] == "this is the callsign of your own station"
    assert not api.gw.runtime.sessions and not api.store.outbox_page(None, 10)


def test_a_retry_gets_its_message_even_at_the_limits(tmp_path: Path) -> None:
    # Decision 0071: the key is looked up before the rate limit and the queue
    # cap, so a client repeating a submission it already made gets that message
    # back, not 429; only a new submission meets the limits.
    api = Api(tmp_path, ApiConfig(submissions_per_minute=2, max_queued=2))
    body = {"to": B, "text": "first"}
    first = api.http.post("/api/v1/messages", headers=api.h("user", "k1"), json=body)
    assert first.status_code == 202
    api.http.post("/api/v1/messages", headers=api.h("user", "k2"), json={"to": B, "text": "2"})
    new = api.http.post(
        "/api/v1/messages", headers=api.h("user", "k3"), json={"to": B, "text": "3"}
    )
    assert new.status_code == 429  # both limits reached for new messages
    again = api.http.post("/api/v1/messages", headers=api.h("user", "k1"), json=body)
    assert again.status_code == 200 and again.json()["uid"] == first.json()["uid"]
    other = api.http.post(
        "/api/v1/messages", headers=api.h("user", "k1"), json={"to": B, "text": "x"}
    )
    assert other.status_code == 409  # the same key for a different message
    api.store.close()


def test_a_large_body_is_refused_before_parsing_and_authentication(api: Api) -> None:
    from pyrsos.gateway.api.app import MAX_BODY

    big = b'{"to": "QD1ABC", "text": "' + b"x" * MAX_BODY + b'"}'
    for headers in ({}, api.h("user", "k1")):  # without a token too: refused first
        r = api.http.post(
            "/api/v1/messages", content=big, headers={**headers, "Content-Type": "application/json"}
        )
        assert r.status_code == 413

    def chunks():  # type: ignore[no-untyped-def]
        for _ in range(MAX_BODY // 1024 + 2):  # no Content-Length: counted as it arrives
            yield b"x" * 1024

    streamed = api.http.post("/api/v1/messages", content=chunks(), headers=api.h("user", "k2"))
    assert streamed.status_code == 413
    long_text = {"to": B, "text": "x" * 4097}  # within the body limit, over the field's
    r = api.http.post("/api/v1/messages", headers=api.h("user", "k3"), json=long_text)
    assert r.status_code == 422
    assert api.http.get("/api/v1/status", headers=api.h("viewer")).status_code == 200


# ------------------------------------------------------- decision 0081


def test_a_lone_surrogate_is_refused_not_a_server_error(api: Api) -> None:
    # JSON can carry an unpaired UTF-16 half, which UTF-8 cannot: 422, not 500.
    body = b'{"to": "QD1ABC", "text": "a\\ud800b"}'
    r = api.http.post(
        "/api/v1/messages",
        content=body,
        headers={**api.h("user", "k1"), "Content-Type": "application/json"},
    )
    assert r.status_code == 422


def test_message_lists_come_in_pages(tmp_path: Path) -> None:
    # The contract: newest first by store ID, `*_before` strictly older, a bounded
    # page, the lists in their usual fields with `next` beside them, null at the
    # end, and nothing stored changes.
    from typing import Any

    from pyrsos.apps.im import Message

    api = Api(tmp_path, ApiConfig(submissions_per_minute=100, max_queued=100))
    for n in range(7):
        api.store.commit_if_new(B, Message(1_000 + n, 100 + n, f"in {n}"), 200 + n)
        api.http.post(
            "/api/v1/messages", headers=api.h("user", f"o{n}"), json={"to": B, "text": f"out {n}"}
        )
    user = api.h("user")

    def page(**q: int) -> dict[str, Any]:
        query = "&".join(f"{k}={v}" for k, v in q.items())
        return api.http.get(f"/api/v1/messages?{query}", headers=user).json()

    first = page(limit=3)
    assert [m["text"] for m in first["inbox"]] == ["in 4", "in 5", "in 6"]
    assert len(first["outbox"]) == 3 and first["next"]["inbox"] is not None
    seen = [m["id"] for m in first["inbox"]]
    cursor = first["next"]["inbox"]
    # The cursor is the last ID of the page: the next page starts strictly below it.
    assert cursor == min(seen)
    arrived = 0
    while cursor is not None:
        api.store.commit_if_new(B, Message(5_000 + cursor, 999, "new"), 999)  # arrives meanwhile
        arrived += 1
        nxt = page(limit=3, inbox_before=cursor)
        seen += [m["id"] for m in nxt["inbox"]]
        cursor = nxt["next"]["inbox"]
    original = [i for i in seen if i <= 7]
    assert sorted(original) == list(range(1, 8)) and len(original) == len(set(original))
    assert all(i <= 7 for i in seen)  # new arrivals never appear in older pages
    assert arrived == 2 and len(api.store.inbox()) == 7 + arrived  # nothing deleted
    full = api.http.get("/api/v1/messages", headers=user).json()
    assert full["next"] == {"inbox": None, "outbox": None}  # within one default page
    assert api.http.get("/api/v1/messages?limit=1001", headers=user).status_code == 422
    api.store.close()


def test_a_resume_that_cannot_be_honoured_is_answered_with_resync(api: Api) -> None:
    # A malformed "since" or "run" is not silently treated as a fresh start.
    token = api.tokens["user"]
    for first in ({"since": "12"}, {"since": True}, {"since": -1}, {"since": 3, "run": 7}):
        with api.http.websocket_connect("/api/v1/events") as ws:
            ws.send_json({"token": token, **first})
            assert ws.receive_json()["type"] == "hello"
            assert ws.receive_json()["type"] == "resync", first


def test_a_cursor_beyond_any_store_id_is_refused(api: Api) -> None:
    # Decision 0083: SQLite cannot hold an ID above 2**63 - 1; asking for one is a
    # bad request, not a server error.
    user = api.h("user")
    for name in ("inbox_before", "outbox_before"):
        too_big = api.http.get(f"/api/v1/messages?{name}={2**63}", headers=user)
        assert too_big.status_code == 422
        largest = api.http.get(f"/api/v1/messages?{name}={2**63 - 1}", headers=user)
        assert largest.status_code == 200


def test_station_setup_is_for_the_operator(api: Api) -> None:
    # Guide 4.1: discovered devices and radio profiles are operator-only.
    for path in ("/api/v1/radio/profiles", "/api/v1/radio/devices"):
        for role in ("viewer", "user"):
            assert api.http.get(path, headers=api.h(role)).status_code == 403, (path, role)
    profiles = api.http.get("/api/v1/radio/profiles", headers=api.h("operator")).json()
    g90 = next(p for p in profiles if p["id"] == "xiegu-g90")
    assert (g90["name"], g90["hamlib_model"], g90["ptt"], g90["serial_speed"]) == (
        "Xiegu G90",
        3088,
        "rts",
        19200,
    )
    assert g90["verified_by"] == ["SV1TEU"] and g90["usb"] is None
    assert [p["name"] for p in profiles] == sorted(p["name"] for p in profiles)


def test_the_devices_found_with_their_suggested_models(api: Api) -> None:
    hub = UsbDevice("1-2.1", "10c4", "ea60", "IC-7300 02038316", "Silicon Labs", "CP2102")
    port = SerialPort(
        "/dev/serial/by-id/usb-IC-7300-if00", "IC-7300 02038316", "/dev/ttyUSB0", hub, 0, True
    )
    codec = UsbDevice("1-2.2", "08bb", "2901", None, None, "USB Audio CODEC")
    card = SoundCard("usb-1-2.2", "CODEC", 1, codec, True, True)
    api.gw.find_devices = lambda: Discovery(
        (port,), (card,), (RadioCandidate(hub, (port,), card, ("icom-ic7300",)),)
    )
    body = api.http.get("/api/v1/radio/devices", headers=api.h("operator")).json()
    assert body["supported"] == (sys.platform in ("linux", "win32", "darwin"))
    assert body["radios"] == [
        {
            "usb_path": "1-2.1",
            "serial": ["/dev/serial/by-id/usb-IC-7300-if00"],
            "audio": "usb-1-2.2",
            "models": ["icom-ic7300"],
        }
    ]
    assert body["serial"][0]["stable"] and body["serial"][0]["usb"] == "10c4:ea60"
    assert body["audio"][0] == {
        "id": "usb-1-2.2",
        "name": "CODEC",
        "number": 1,
        "capture": True,
        "playback": True,
        "usb": "08bb:2901",
        "product": "USB Audio CODEC",
    }


def test_a_tune_is_the_operators_and_names_a_frequency(api: Api) -> None:
    # Spec 13.2; decision 0090: the request names a frequency, never a PTT action;
    # the controller's refusal comes back with its reason. A session does not refuse
    # it (decision 0130).

    asked: list[tuple[int, bool]] = []

    async def tune(frequency_hz: int, anyway: bool) -> None:
        if frequency_hz < 14_000_000 and not anyway:
            raise TxDenied("channel_busy")
        asked.append((frequency_hz, anyway))

    user, operator = api.h("user"), api.h("operator")
    body = {"frequency_hz": 14_200_000}
    assert api.http.post("/api/v1/radio/tune", headers=operator, json=body).json() == {
        "detail": "no_tuner"
    }
    api.gw.tune = tune
    assert api.http.post("/api/v1/radio/tune", headers=user, json=body).status_code == 403
    for bad in (
        {},
        {"frequency_hz": 0},
        {"frequency_hz": "14200000"},
        {"frequency_hz": 14_200_000.5},
        {"frequency_hz": 14_200_000, "ptt": 1},
        {"frequency_hz": 14_200_000, "anyway": 1},
    ):
        r = api.http.post("/api/v1/radio/tune", headers=operator, json=bad)
        assert r.status_code == 422, bad
    low = {"frequency_hz": 7_100_000}
    r = api.http.post("/api/v1/radio/tune", headers=operator, json=low)
    assert (r.status_code, r.json()) == (409, {"detail": "channel_busy"})
    r = api.http.post("/api/v1/radio/tune", headers=operator, json={**low, "anyway": True})
    assert r.status_code == 202 and asked.pop() == (7_100_000, True)
    r = api.http.post("/api/v1/radio/tune", headers=operator, json=body)
    assert (r.status_code, r.json()) == (202, {"frequency_hz": 14_200_000, "state": "tuning"})
    high = {"frequency_hz": 1_296_200_000}  # no upper limit: the radio says what it can do
    assert api.http.post("/api/v1/radio/tune", headers=operator, json=high).status_code == 202
    assert asked == [(14_200_000, False), (1_296_200_000, False)]
    assert api.http.post("/api/v1/sessions", headers=operator, json={"peer": B}).status_code == 201
    r = api.http.post("/api/v1/radio/tune", headers=operator, json=body)
    assert r.status_code == 202 and len(asked) == 3


def test_the_operator_pauses_the_station_and_lets_it_continue(api: Api) -> None:
    # Decision 0130.
    user, operator = api.h("user"), api.h("operator")
    r = api.http.post("/api/v1/radio/pause", headers=operator)
    assert (r.status_code, r.json()) == (409, {"detail": "no_radio"})
    held = False

    async def pause(wanted: bool) -> None:
        nonlocal held
        held = wanted

    api.gw.pause = pause
    api.gw.dial = lambda: Dial(14_100_000, 14_100_000, False, held)
    assert api.http.post("/api/v1/radio/pause", headers=user).status_code == 403
    for action, paused in (("pause", True), ("continue", False)):
        r = api.http.post(f"/api/v1/radio/{action}", headers=operator)
        assert r.json() == {"paused_by_operator": paused, "transmit": "ok"} and held is paused
        status = api.http.get("/api/v1/status", headers=user).json()
        assert status["paused"] is status["paused_by_operator"] is paused
        assert api.http.get("/api/v1/radio", headers=user).json()["paused"] is False  # the dial


def test_the_operator_sends_a_waiting_call_anyway(api: Api) -> None:
    # Decision 0130.
    user, operator = api.h("user"), api.h("operator")
    assert api.http.get("/api/v1/status", headers=user).json()["channel_busy"] is False
    key = api.http.post("/api/v1/sessions", headers=operator, json={"peer": B}).json()["id"]
    url = f"/api/v1/sessions/{key}/send-anyway"
    assert api.http.post(url, headers=operator).json() == {"detail": "no_radio"}
    answers = {key: "ok"}
    api.gw.send_anyway = lambda asked: answers.pop(asked, "not_calling")
    api.gw.channel_busy = lambda: True
    assert api.http.get("/api/v1/status", headers=user).json()["channel_busy"] is True
    api.gw.transmitting = lambda: True  # what it hears is the station's own (0134)
    now = api.http.get("/api/v1/status", headers=user).json()
    assert (now["channel_busy"], now["transmitting"]) == (False, True)
    api.gw.transmitting = lambda: False
    assert api.http.post(url, headers=user).status_code == 403
    r = api.http.post(url, headers=operator)
    assert (r.status_code, r.json()) == (202, {"id": key, "state": "sending"})
    r = api.http.post(url, headers=operator)
    assert (r.status_code, r.json()) == (409, {"detail": "not_calling"})
    assert api.http.post("/api/v1/sessions/99/send-anyway", headers=operator).status_code == 404


def test_the_operator_moves_a_session_to_another_frequency(api: Api) -> None:
    # Decision 0133.
    user, operator = api.h("user"), api.h("operator")
    key = api.http.post("/api/v1/sessions", headers=operator, json={"peer": B}).json()["id"]
    assert api.http.get("/api/v1/sessions", headers=user).json()[0]["can_move"] is False
    url, body = f"/api/v1/sessions/{key}/move", {"frequencies_hz": [7_120_000, 7_125_000]}
    assert api.http.post(url, headers=operator, json=body).json() == {"detail": "no_radio"}
    asked: list[Any] = []

    def move(session: int, frequencies_hz: tuple[int, ...]) -> str:
        asked.append((session, frequencies_hz))
        return "ok" if len(asked) == 1 else "moving"

    api.gw.move, api.gw.can_move = move, lambda session: session == key
    assert api.http.get("/api/v1/sessions", headers=user).json()[0]["can_move"] is True
    assert api.http.post(url, headers=user, json=body).status_code == 403
    r = api.http.post(url, headers=operator, json=body)
    assert (r.status_code, r.json()) == (202, {"id": key, "state": "moving"})
    assert asked == [(key, (7_120_000, 7_125_000))]
    r = api.http.post(url, headers=operator, json=body)
    assert (r.status_code, r.json()) == (409, {"detail": "moving"})
    for wrong in ([], [1, 2, 3, 4], [0], [2**32], ["7120000"]):
        r = api.http.post(url, headers=operator, json={"frequencies_hz": wrong})
        assert r.status_code == 422
    url = "/api/v1/sessions/99/move"
    assert api.http.post(url, headers=operator, json=body).status_code == 404


def test_the_operator_sets_and_tests_the_levels(api: Api) -> None:
    # Decision 0132.
    user, operator = api.h("user"), api.h("operator")
    url = "/api/v1/levels"
    assert api.http.get(url, headers=user).status_code == 409  # the simulator has no card

    class Kept:
        row: tuple[int | None, int | None] = (None, None)

        def levels(self) -> tuple[int | None, int | None]:
            return self.row

        def set_levels(self, transmit: int | None, receive: int | None) -> None:
            self.row = transmit, receive

    class Card:
        gain = 1.0

        def heard_level(self) -> Heard | None:
            return Heard(-20.0, -41.26)

        def hear_anew(self) -> None: ...

    outcomes: list[bool | Exception] = [True, False, TxDenied("paused"), NoCard()]

    async def send() -> bool:
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    kept = Kept()
    held = api.gw.levels = Levels(kept, logging.getLogger("test"), send)
    api.gw.test_levels = held.test
    r = api.http.post(url, headers=operator, json={"transmit": 40})
    assert (r.status_code, r.json()) == (409, {"detail": "no_sound_card"})
    asyncio.run(held.opened(Card(), Mixers()))
    held.work(True)
    r = api.http.get(url, headers=user).json()
    assert r["heard"] == {"peak_dbfs": -20.0, "rms_dbfs": -41.3, "advice": "good"}
    assert r["receive_state"] == "radio" and not r["transmit_checked"]
    held._busy = asyncio.Lock()  # the first loop's
    assert api.http.post(url, headers=user, json={"transmit": 40}).status_code == 403
    for body in ({"transmit": 101}, {"transmit": "40"}, {"other": 1}, {"receive": 50}):
        assert api.http.post(url, headers=operator, json=body).status_code == 422, body
    r = api.http.post(url, headers=operator, json={"transmit": 40})
    assert r.json()["transmit"] == 40 and kept.row == (40, None)
    test = url + "/test"
    assert api.http.post(test, headers=user, json={"load_connected": True}).status_code == 403
    assert api.http.post(test, headers=operator, json={"load_connected": False}).status_code == 422
    assert len(outcomes) == 4
    for answer in ((200, {"sent": True}), (200, {"sent": False})):
        r = api.http.post(test, headers=operator, json={"load_connected": True})
        assert (r.status_code, r.json()) == answer
    for detail in ("paused", "no_sound_card"):
        r = api.http.post(test, headers=operator, json={"load_connected": True})
        assert (r.status_code, r.json()) == (409, {"detail": detail})

    # The check: one question after each burst, and the level kept at its end.
    check, tried = url + "/check", list[int | None]()

    async def tried_at(transmit: int | None) -> bool:
        tried.append(transmit)
        return await held.test(transmit)

    api.gw.test_levels = tried_at

    def step(answer: float | str | None = None, load: bool = True) -> Any:
        body = {"load_connected": load, **({} if answer is None else {"answer": answer})}
        return api.http.post(check, headers=operator, json=body)

    assert step(4).json() == {"detail": "no_check"}
    assert step(load=False).status_code == 422 and not tried
    outcomes += [True, TxDenied("duty_cycle"), False, True, True, True]
    assert step().json() == {
        "state": "asking",
        "first": True,
        "sent": True,
        "level": 9,
        "power_w": None,
        "loudest": False,
    }
    assert step(4).json() == {"detail": "duty_cycle"}  # the answer counted all the same
    assert step("again").json()["sent"] is False
    assert step("again").json() == {
        "state": "asking",
        "first": False,
        "sent": True,
        "level": 16,
        "power_w": None,
        "loudest": False,
    }
    assert step(7.5).json()["level"] == 23
    assert step("more").status_code == step(-1).status_code == 422
    assert step(8).json()["level"] == 30  # a louder one makes sure (decision 0169)
    assert step(8).json() == {
        "state": "done",
        "first": False,
        "sent": None,
        "level": 16,
        "power_w": 7.5,
        "loudest": False,
    }
    assert tried == [9, 16, 16, 16, 23, 30] and kept.row == (16, None)
    assert step("again").status_code == 409  # it is over


def test_an_untested_system_transmits_once_an_operator_allows_it(api: Api) -> None:
    # Decision 0182. Asked once: the answer is kept, and a second one changes nothing.
    from tests.unit.gateway.test_txcontrol import denied, setup

    viewer, user, operator = api.h("viewer"), api.h("user"), api.h("operator")
    url = "/api/v1/radio/confirm-untested"
    assert api.http.post(url, headers=operator).json() == {"transmit": "ok"}  # nothing to allow
    _, _, ctl = setup()
    ctl.unconfirmed = True
    allowed: list[bool] = []

    def confirm() -> None:
        allowed.append(True)
        ctl.unconfirmed = False

    api.gw.unconfirmed, api.gw.confirm_untested = lambda: ctl.unconfirmed, confirm
    status = api.http.get("/api/v1/status", headers=viewer).json()
    assert (status["transmit"], status["unconfirmed"]) == ("not_confirmed", True)
    assert denied(ctl) == "not_confirmed"
    assert api.http.post(url, headers=user).status_code == 403 and not allowed
    for _ in range(2):
        assert api.http.post(url, headers=operator).json() == {"transmit": "ok"}
    assert allowed == [True]
    status = api.http.get("/api/v1/status", headers=viewer).json()
    assert (status["transmit"], status["unconfirmed"]) == ("ok", False)
    # A fault is named first: there is more to do about it.
    ctl.unconfirmed, api.gw.inhibited = True, lambda: "radio_fault"
    assert api.http.get("/api/v1/radio", headers=viewer).json()["transmit"] == "radio_fault"


def test_a_user_stops_transmitting_and_only_an_operator_recovers(api: Api) -> None:
    # Decision 0096: the stop is the controller's emergency stop, for a user or an
    # operator; recovery is the operator's and lifts the inhibit only once PTT
    # reads back released; every attempt is published with who made it.
    import asyncio

    from tests.unit.gateway.test_txcontrol import setup

    viewer, user, operator = api.h("viewer"), api.h("user"), api.h("operator")
    assert api.http.post("/api/v1/radio/stop", headers=user).json() == {"detail": "no_radio"}
    assert api.http.post("/api/v1/radio/recover", headers=operator).json() == {"detail": "no_radio"}
    _, radio, ctl = setup()
    api.gw.stop, api.gw.recover = ctl.emergency_stop, ctl.recover
    api.gw.inhibited = lambda: ctl.inhibited
    published: list[tuple[str, dict[str, Any]]] = []
    publish = api.gw.events.publish
    api.gw.events.publish = lambda t, d: published.append((t, d)) or publish(t, d)  # type: ignore[method-assign]

    assert api.http.post("/api/v1/radio/stop", headers=viewer).status_code == 403
    r = api.http.post("/api/v1/radio/stop", headers=user)
    assert (r.status_code, r.json()) == (200, {"transmit": "emergency_stop"})
    assert ctl.inhibited == "emergency_stop" and not radio.keyed
    assert not asyncio.run(ctl.recovered())  # held for the operator

    assert api.http.post("/api/v1/radio/recover", headers=user).status_code == 403
    radio.healthy = False
    r = api.http.post("/api/v1/radio/recover", headers=operator)
    assert (r.status_code, r.json()) == (409, {"detail": "radio_unhealthy"})
    assert ctl.inhibited == "emergency_stop"
    radio.healthy = True
    r = api.http.post("/api/v1/radio/recover", headers=operator)
    assert (r.status_code, r.json()) == (200, {"transmit": "ok", "cleared": "emergency_stop"})
    assert ctl.inhibited is None
    r = api.http.post("/api/v1/radio/recover", headers=operator)
    assert (r.status_code, r.json()) == (409, {"detail": "not_inhibited"})

    kinds = [(t, d.get("refusal"), d.get("reason")) for t, d in published]
    assert kinds == [
        ("radio.stopped", None, None),
        ("radio.recovery_refused", "radio_unhealthy", "emergency_stop"),
        ("radio.inhibit_cleared", None, "emergency_stop"),
        ("radio.recovery_refused", "not_inhibited", None),
    ]
    assert all(d["by"] for _, d in published)


class FailingDb:
    """The store's connection, with every statement for which ``fails(sql)`` is
    true answered by a database error, as a full disk or a failing card would."""

    def __init__(self, db: sqlite3.Connection, fails: Callable[[str], bool]) -> None:
        self.db, self.fails = db, fails

    def execute(self, sql: str, *args: Any) -> sqlite3.Cursor:
        if self.fails(sql):
            raise sqlite3.OperationalError("disk I/O error")
        return self.db.execute(sql, *args)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.db, name)


def test_a_failing_store_is_a_stated_error_never_a_bare_500(
    api: Api, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Decision 0093: a token cannot be checked against a failing store, so every
    # endpoint answers 503 store_unavailable, and the log says what failed where.
    real = api.store.db
    monkeypatch.setattr(api.store, "db", FailingDb(real, lambda sql: "api_client" in sql))
    for method, path in ROUTES:
        for role in ("viewer", "operator"):
            r = api.http.request(method, path, headers=api.h(role), json={})
            assert (r.status_code, r.json()) == (503, {"detail": "store_unavailable"}), (
                method,
                path,
            )
    r = api.http.get("/api/v1/status", headers={"Authorization": "Bearer pyr_wrong"})
    assert r.status_code == 503  # unknown, not refused: the token could not be checked
    assert api.http.get("/api/v1/status").status_code == 401  # no token: nothing to check
    assert "store failed on GET /api/v1/status: client_by_token: disk I/O error" in caplog.text
    assert "disk I/O error" not in r.text  # the cause stays in the log
    # Reading the messages fails alone when only they cannot be read.
    monkeypatch.setattr(api.store, "db", FailingDb(real, lambda sql: "FROM im_inbox" in sql))
    assert api.http.get("/api/v1/status", headers=api.h("user")).status_code == 200
    r = api.http.get("/api/v1/messages", headers=api.h("user"))
    assert (r.status_code, r.json()) == (503, {"detail": "store_unavailable"})


def test_a_submission_the_store_fails_is_stored_once_or_not_at_all(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Decision 0093: a failure before the commit stores nothing; one after it leaves
    # the message stored, and the same key sent again returns it, queued once (G01).
    real = api.store.db
    body = {"to": B, "text": "QRV?"}
    monkeypatch.setattr(api.store, "db", FailingDb(real, lambda sql: "INTO im_outbox" in sql))
    r = api.http.post("/api/v1/messages", headers=api.h("user", "k1"), json=body)
    assert (r.status_code, r.json()) == (503, {"detail": "store_unavailable"})
    assert api.store.outbox_all() == [] and not real.in_transaction
    committed = False

    def after_the_commit(sql: str) -> bool:
        nonlocal committed
        failing = committed and sql.lstrip().startswith("SELECT")
        committed = committed or sql == "COMMIT"
        return failing

    monkeypatch.setattr(api.store, "db", FailingDb(real, after_the_commit))
    r = api.http.post("/api/v1/messages", headers=api.h("user", "k2"), json=body)
    assert (r.status_code, r.json()) == (503, {"detail": "store_unavailable"})
    monkeypatch.setattr(api.store, "db", real)
    stored = api.store.outbox_all()
    assert [e.message.text for e in stored] == ["QRV?"]
    again = api.http.post("/api/v1/messages", headers=api.h("user", "k2"), json=body)
    assert again.status_code == 200 and again.json()["id"] == stored[0].id
    assert len(api.store.outbox_all()) == 1


def test_the_event_stream_closes_try_again_on_a_failing_store(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(api.store, "db", FailingDb(api.store.db, lambda sql: "api_client" in sql))
    with api.http.websocket_connect("/api/v1/events") as ws:
        ws.send_json({"token": api.tokens["viewer"]})
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    assert (closed.value.code, closed.value.reason) == (1013, "store_unavailable")


def test_the_running_gateway_says_where_its_page_is_and_how_to_sign_in(tmp_path: Path) -> None:
    from pyrsos.gateway.__main__ import running_note
    from pyrsos.gateway.config import load_config

    station = tmp_path / "station.toml"
    station.write_text(
        f'[station]\ncallsign = "{A}"\n[radio]\nkind = "sim"\n[store]\npath = "a.sqlite3"\n'
    )
    config = load_config(station)
    note = running_note(config, "hamrasp")
    assert note.startswith(f"The Pyrsos gateway for {A} is running.")
    assert "Open http://127.0.0.1:8080/ in a browser on this machine." in note
    assert "ssh -L 8080:127.0.0.1:8080 hamrasp" in note
    assert f"uv run python -m pyrsos.gateway.tokens {station} add NAME operator" in note


def test_the_page_is_named_by_the_address_the_gateway_listens_on() -> None:
    # On this machine only: that address, and the tunnel to it. On every address:
    # the machine's name. On one other address: that address, which another
    # machine reaches, rather than a name it may not resolve.
    from pathlib import Path

    from pyrsos.gateway.config import ApiConfig
    from pyrsos.gateway.reach import reach

    def lines(listen: str, tls: bool = False) -> list[str]:
        cert = Path("cert.pem") if tls else None
        return reach(ApiConfig(listen=listen, port=8443, tls_cert=cert, tls_key=cert), "hamrasp")

    assert lines("127.0.0.2")[0] == "Open http://127.0.0.2:8443/ in a browser on this machine."
    assert lines("127.0.0.2")[2] == "  ssh -L 8443:127.0.0.2:8443 hamrasp"
    assert lines("::1")[0] == "Open http://[::1]:8443/ in a browser on this machine."
    assert lines("localhost")[2] == "  ssh -L 8443:localhost:8443 hamrasp"
    for wildcard in ("0.0.0.0", "::"):
        assert lines(wildcard, tls=True) == ["Open https://hamrasp:8443/ in a browser."]
    assert lines("192.168.1.199", tls=True) == ["Open https://192.168.1.199:8443/ in a browser."]
    assert lines("fd00::7", tls=True) == ["Open https://[fd00::7]:8443/ in a browser."]


def test_the_operator_chooses_the_frequency_and_a_session_stays_behind(api: Api) -> None:
    # Decision 0119: the operator's alone, on whatever frequency the dial is; with a
    # session open the choice has to say that it ends.
    user, operator = api.h("user"), api.h("operator")
    url = "/api/v1/radio/use-frequency"
    assert api.http.post(url, headers=operator, json={}).json() == {"detail": "no_radio"}
    dial = Dial(5_351_500, 14_100_000, True)
    answers = ["radio_busy", "ok", "ok", "ok"]

    asked: list[tuple[int | None, bool]] = []

    async def use(dial_hz: int | None, narrow_only: bool) -> str:
        nonlocal dial
        asked.append((dial_hz, narrow_only))
        result = answers.pop(0)
        if result == "ok":
            at = dial_hz or 5_351_500
            dial = Dial(at, at, False, False, "USB", "USB", narrow_only=narrow_only)
        return result

    api.gw.use_frequency, api.gw.dial = use, lambda: dial
    assert api.http.get("/api/v1/status", headers=user).json()["paused"] is True
    assert api.http.get("/api/v1/radio", headers=user).json()["dial_hz"] == 5_351_500
    assert api.http.post(url, headers=user, json={}).status_code == 403
    for wrong in (0, -7_000_000, "7000000"):
        r = api.http.post(url, headers=operator, json={"frequency_hz": wrong})
        assert r.status_code == 422 and not asked
    r = api.http.post(url, headers=operator, json={})
    assert (r.status_code, r.json()["detail"]) == (409, "radio_busy") and dial.paused
    r = api.http.post(url, headers=operator, json={})
    assert r.json() == {
        "works_on_hz": 5_351_500,
        "mode": "USB",
        "mode_fits": True,
        "narrow_only": False,
        "sessions_ended": 0,
    }
    key = api.http.post("/api/v1/sessions", headers=operator, json={"peer": B}).json()["id"]
    dial = Dial(5_351_500, 5_351_500, True, False, "CW", "USB")
    r = api.http.post(url, headers=operator, json={})
    assert r.json()["sessions_ended"] == 0  # only the mode was another (decision 0132)
    dial = Dial(5_351_500, 14_100_000, True)
    r = api.http.post(url, headers=operator, json={})
    assert (r.status_code, r.json()["detail"]) == (409, "session_active") and len(answers) == 1
    r = api.http.post(url, headers=operator, json={"end_sessions": True})
    assert r.json()["sessions_ended"] == 1
    assert api.station.runtime.sessions[key].left  # without a goodbye (decision 0128)
    assert api.station.runtime.sessions[key].state.phase.value == "closed"
    # A band of Pyrsos-IM: the frequency is given, and the radio goes there.
    bands = {b["band"]: b for b in api.http.get("/api/v1/im/frequencies", headers=user).json()}
    assert len(bands) == 10 and bands["20 m"]["frequency_hz"] == 14_113_000
    assert [b for b in bands if bands[b]["narrow_only"]] == ["30 m"]
    answers.append("ok")
    body = {k: bands["30 m"][k] for k in ("frequency_hz", "narrow_only")}
    r = api.http.post(url, headers=operator, json=body).json()
    assert r["works_on_hz"] == 10_129_500 and r["narrow_only"]
    assert asked[-1] == (10_129_500, True) and asked[0] == (None, False)
    # One that the operator typed: any frequency, and on 30 m the narrow signal.
    for hz, narrow in ((10_141_000, True), (13_560_000, False), (432_100_000, False)):
        answers.append("ok")
        r = api.http.post(url, headers=operator, json={"frequency_hz": hz}).json()
        assert (r["works_on_hz"], r["narrow_only"]) == (hz, narrow) == asked[-1]


def test_the_operator_brings_the_radio_back(api: Api) -> None:
    # Decision 0157: nothing else changes, whatever sessions are open.
    url, operator = "/api/v1/radio/back", api.h("operator")
    assert api.http.post(url, headers=api.h("user")).status_code == 403
    r = api.http.post(url, headers=operator)
    assert (r.status_code, r.json()) == (409, {"detail": "no_radio"})
    answers = ["frequency_refused", "ok"]

    async def back() -> str:
        return answers.pop(0)

    api.gw.go_back = back
    api.gw.dial = lambda: Dial(14_113_000, 14_113_000, False, False, "USB", "USB")
    r = api.http.post(url, headers=operator)
    assert (r.status_code, r.json()) == (409, {"detail": "frequency_refused"})
    r = api.http.post(url, headers=operator)
    assert r.json() == {"dial_hz": 14_113_000, "mode": "USB", "paused": False}


def test_the_operator_says_that_a_card_in_another_port_is_the_stations(api: Api) -> None:
    # Decision 0141.
    usb = UsbDevice("1-2.2", "08bb", "2901", None, None, "USB Audio CODEC")
    found = SoundCard("usb-1-2.2", "CODEC", 1, usb, True, True)
    path, card = "/api/v1/radio/use-card", {"id": found.id}
    assert api.http.post(path, headers=api.h("user"), json=card).status_code == 403
    r = api.http.post(path, headers=api.h("operator"), json=card)
    assert (r.status_code, r.json()) == (409, {"detail": "card_not_there"})  # no real card
    chosen: list[str] = []

    def use(card_id: str) -> bool:
        chosen.append(card_id)
        return card_id == found.id

    api.gw.use_card, api.gw.moved_card = use, lambda: found
    api.gw.sound_card = lambda: DeviceRef("usb-9-9", "CODEC")
    radio = api.http.get("/api/v1/radio", headers=api.h("viewer")).json()
    assert radio["audio"] == "CODEC" and radio["audio_moved"]["id"] == found.id
    assert api.http.post(path, headers=api.h("operator"), json=card).json() == card
    other = api.http.post(path, headers=api.h("operator"), json={"id": "usb-1-1"})
    assert other.status_code == 409 and chosen == [found.id, "usb-1-1"]
