# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup mode: the four checks, the one-time code and the claim (decision 0094,
points 1 to 3 and 7)."""

import asyncio
import logging
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from pyrsos.gateway.__main__ import main, run
from pyrsos.gateway.api.auth import HERE, token_hash
from pyrsos.gateway.api.local import is_loopback, refusal
from pyrsos.gateway.api.setup_mode import (
    WRONG_CODES_ALLOWED,
    SetupCode,
    SetupMode,
    announce,
    create_setup_app,
)
from pyrsos.gateway.logs import LOGGER
from pyrsos.gateway.station_setup import STORE_NAME
from pyrsos.gateway.store import Store

PORT = 8080
LOCAL = ("127.0.0.1", 50000)
JSON = {"Content-Type": "application/json"}


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    with Store(tmp_path / "gateway.sqlite3") as s:
        yield s


@pytest.fixture
def logged() -> Iterator[list[str]]:
    """The gateway logger's messages, whatever handlers earlier tests left on it."""
    lines: list[str] = []

    class Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            lines.append(record.getMessage())

    logger, handler = logging.getLogger(LOGGER), Collect(logging.DEBUG)
    level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    try:
        yield lines
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)


@pytest.fixture
def setup(store: Store) -> SetupMode:
    return SetupMode(store, PORT)


def http(
    setup: SetupMode, client: tuple[str, int] = LOCAL, host: str = "127.0.0.1:8080"
) -> TestClient:
    return TestClient(create_setup_app(setup), base_url=f"http://{host}", client=client)


def claim(c: TestClient, code: str, name: str = "browser", **headers: str) -> Any:
    return c.post(
        "/api/v1/setup/claim", json={"code": code, "name": name}, headers={**JSON, **headers}
    )


# ----------------------------------------------------------- the four checks


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "127.8.9.10", "::1", "::ffff:127.0.0.1", "::ffff:127.0.0.9"],
)
def test_loopback_addresses(address: str) -> None:
    assert is_loopback(address)


@pytest.mark.parametrize(
    "address", ["192.168.1.10", "10.0.0.1", "::ffff:192.168.1.10", "fe80::1", "testclient", ""]
)
def test_other_addresses(address: str) -> None:
    assert not is_loopback(address)


def ok_headers(**extra: str) -> dict[str, str]:
    return {"host": "127.0.0.1:8080", **extra}


@pytest.mark.parametrize(
    "host", ["127.0.0.1", "127.0.0.1:8080", "localhost", "LOCALHOST:9000", "[::1]", "[::1]:8080"]
)
def test_loopback_host_headers_pass(host: str) -> None:
    assert refusal(LOCAL, {"host": host}, PORT) is None


@pytest.mark.parametrize(
    "host",
    [
        "",
        "example.org",
        "127.0.0.1.example.org",
        "localhost.evil",
        "127.0.0.1:80x",
        "192.168.1.5:8080",
        "[::2]:8080",
    ],
)
def test_other_host_headers_fail(host: str) -> None:
    assert refusal(LOCAL, {"host": host}, PORT) is not None


def test_the_peer_is_read_from_the_socket_not_from_headers() -> None:
    assert refusal(("192.168.1.10", 4000), ok_headers(), PORT) is not None
    assert refusal(None, ok_headers(), PORT) is not None


@pytest.mark.parametrize("name", ["forwarded", "x-forwarded-for", "x-real-ip"])
def test_a_relayed_request_fails(name: str) -> None:
    assert refusal(LOCAL, ok_headers(**{name: "127.0.0.1"}), PORT) is not None


@pytest.mark.parametrize(
    "origin", ["http://127.0.0.1:8080", "http://localhost:8080", "http://[::1]:8080"]
)
def test_the_gateways_own_origin_passes(origin: str) -> None:
    assert refusal(LOCAL, ok_headers(origin=origin), PORT) is None


@pytest.mark.parametrize(
    "origin",
    [
        "null",
        "https://127.0.0.1:8080",
        "http://127.0.0.1:9000",
        "http://127.0.0.1",
        "http://example.org",
        "http://evil.example:8080",
        "127.0.0.1:8080",
    ],
)
def test_another_origin_fails(origin: str) -> None:
    assert refusal(LOCAL, ok_headers(origin=origin), PORT) is not None


def test_a_failed_check_answers_403_and_is_logged(setup: SetupMode, logged: list[str]) -> None:
    cases = [
        http(setup, client=("192.168.1.10", 5000)),
        http(setup, host="evil.example:8080"),
    ]
    for c in cases:
        r = claim(c, setup.code.value)
        assert (r.status_code, r.json()) == (403, {"detail": "setup_local_only"})
    r = claim(http(setup), setup.code.value, **{"X-Forwarded-For": "1.2.3.4"})
    assert r.status_code == 403
    r = claim(http(setup), setup.code.value, Origin="http://evil.example")
    assert r.status_code == 403
    assert setup.code.wrong == 0 and not setup.code.spent  # refused before the code is read
    assert sum(line.startswith("setup: refused") for line in logged) == 4


def test_no_cors_headers_and_json_only(setup: SetupMode) -> None:
    c = http(setup)
    r = c.options(
        "/api/v1/setup/claim",
        headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert "access-control-allow-origin" not in r.headers
    form = c.post("/api/v1/setup/claim", data={"code": setup.code.value, "name": "x"})
    assert (form.status_code, form.json()) == (415, {"detail": "json_required"})
    text = c.post(
        "/api/v1/setup/claim",
        content=f'{{"code": "{setup.code.value}", "name": "x"}}',
        headers={"Content-Type": "text/plain"},
    )
    assert text.status_code == 415
    assert not setup.code.spent


# ------------------------------------------------------------ setup mode serves


def test_every_other_endpoint_answers_setup_mode(setup: SetupMode) -> None:
    c = http(setup)
    for path in ("/api/v1/state", "/api/v1/radio", "/api/v1/messages", "/api/v1/anything"):
        r = c.get(path)
        assert (r.status_code, r.json()) == (503, {"detail": "setup_mode"})
    assert c.post("/api/v1/sessions", json={"peer": "Q9ZZ"}).status_code == 503


def test_the_web_interface_is_served_with_its_headers(setup: SetupMode) -> None:
    c = http(setup)
    page = c.get("/")
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert c.get("/ui/app.js").status_code == 200
    assert c.get("/ui/other.js").status_code == 404


def test_the_event_stream_closes_in_setup_mode(setup: SetupMode) -> None:
    from starlette.websockets import WebSocketDisconnect

    with (
        pytest.raises(WebSocketDisconnect) as closed,
        http(setup).websocket_connect("/api/v1/events") as ws,
    ):
        ws.receive_text()
    assert closed.value.code == 1013


# ------------------------------------------------------------------- the code


def test_the_code_has_128_bits_and_differs_each_run() -> None:
    a, b = SetupCode(), SetupCode()
    assert len(a.value) == 32 and int(a.value, 16) >= 0
    assert a.value != b.value
    assert a.shown().replace("-", "") == a.value and a.shown().count("-") == 7


def test_a_right_code_issues_the_first_operator_token(setup: SetupMode, store: Store) -> None:
    r = claim(http(setup), setup.code.shown().upper(), name="laptop")
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == "laptop" and body["role"] == "operator"
    token = body["token"]
    assert store.client_by_token(token_hash(token))[1:] == ("laptop", "operator")
    raw = store.db.execute("SELECT token_hash FROM api_client").fetchall()
    assert raw == [(token_hash(token),)]  # the hash only, never the token


def test_the_name_of_this_computer_cannot_be_claimed(setup: SetupMode, store: Store) -> None:
    r = claim(http(setup), setup.code.value, name=HERE)  # it could never be revoked
    assert r.status_code == 409 and store.client_by_name(HERE) is None
    assert claim(http(setup), setup.code.value, name="laptop").status_code == 200


def test_a_claimed_code_cannot_be_claimed_again(setup: SetupMode) -> None:
    c = http(setup)
    assert claim(c, setup.code.value).status_code == 200
    r = claim(c, setup.code.value, name="second")
    assert (r.status_code, r.json()) == (403, {"detail": "setup_code_unavailable"})


def test_five_wrong_codes_discard_it(setup: SetupMode, logged: list[str]) -> None:
    c = http(setup)
    for _ in range(WRONG_CODES_ALLOWED):
        r = claim(c, "0" * 32)
        assert (r.status_code, r.json()) == (403, {"detail": "setup_code_wrong"})
    r = claim(c, setup.code.value)
    assert (r.status_code, r.json()) == (403, {"detail": "setup_code_unavailable"})
    assert any("discarded" in line for line in logged)


def test_a_name_in_use_does_not_spend_the_code(setup: SetupMode, store: Store) -> None:
    store.client_add("laptop", "viewer", token_hash("old"), None)
    c = http(setup)
    r = claim(c, setup.code.value, name="laptop")
    assert (r.status_code, r.json()) == (409, {"detail": "client_name_taken"})
    assert claim(c, setup.code.value, name="browser").status_code == 200


def test_the_code_is_never_logged(setup: SetupMode, logged: list[str]) -> None:
    c = http(setup)
    wrong = "abcd" * 8
    claim(c, wrong)
    token = claim(c, setup.code.value).json()["token"]
    for secret in (setup.code.value, setup.code.shown(), wrong, token):
        assert not any(secret in line for line in logged)
    assert any("claimed" in line for line in logged)


def test_claims_at_once_are_taken_one_by_one(store: Store) -> None:
    code = SetupCode()
    tokens: list[str] = []
    refused: list[int] = []
    start = threading.Barrier(7)

    def attempt(i: int) -> None:
        start.wait()
        try:
            tokens.append(code.claim(code.value if i < 4 else "f" * 32, f"c{i}", store))
        except HTTPException as e:
            refused.append(e.status_code)

    threads = [threading.Thread(target=attempt, args=(i,)) for i in range(7)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(tokens) == 1  # three wrong codes cannot discard it
    assert refused == [403] * 6
    assert code.spent and code.wrong <= 3


def test_wrong_codes_at_once_are_each_counted(store: Store) -> None:
    code = SetupCode()
    start = threading.Barrier(WRONG_CODES_ALLOWED - 1)

    def attempt() -> None:
        start.wait()
        with pytest.raises(HTTPException):
            code.claim("f" * 32, "x", store)

    threads = [threading.Thread(target=attempt) for _ in range(WRONG_CODES_ALLOWED - 1)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert code.wrong == WRONG_CODES_ALLOWED - 1 and not code.spent
    assert code.claim(code.value, "laptop", store).startswith("pyr_")


# ------------------------------------------------------- printed, never logged


def test_the_announcement_names_address_code_and_tunnel(setup: SetupMode) -> None:
    text = announce(setup, "hamrasp", "station.toml")
    assert "http://127.0.0.1:8080/" in text
    assert setup.code.shown() in text
    assert "ssh -L 8080:127.0.0.1:8080 hamrasp" in text
    assert "python -m pyrsos.gateway.setup station.toml" in text  # the other way (0094, 8)
    assert "not finished" not in text


# --------------------------------------------- when the gateway enters setup mode


def test_a_missing_station_file_starts_setup_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import pyrsos.gateway.__main__ as gateway

    seen: list[tuple[Path, int]] = []

    async def fake_setup(path: Path, port: int) -> int:
        seen.append((path, port))
        return 0

    monkeypatch.setattr(gateway, "setup_mode", fake_setup)
    assert main([str(tmp_path / "station.toml"), "--port", "8099"]) == 0
    assert seen == [(tmp_path / "station.toml", 8099)]


def test_a_file_that_exists_never_starts_setup_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import asyncio

    import pyrsos.gateway.__main__ as gateway

    async def no_setup(path: Path, port: int) -> int:
        raise AssertionError("setup mode with a station file")

    monkeypatch.setattr(gateway, "setup_mode", no_setup)
    path = tmp_path / "station.toml"
    path.write_text("not toml [", encoding="utf-8")
    assert asyncio.run(run(path)) == 1  # refused, as before
    assert path.read_text(encoding="utf-8") == "not toml ["
    if sys.platform != "win32":  # a symlink needs a privilege there
        dangling = tmp_path / "link.toml"
        dangling.symlink_to(tmp_path / "gone.toml")
        assert asyncio.run(run(dangling)) == 1
    assert "gateway:" in capsys.readouterr().err


def test_port_is_for_setup_mode_only(tmp_path: Path) -> None:
    path = tmp_path / "station.toml"
    path.write_text("", encoding="utf-8")
    with pytest.raises(SystemExit) as exited:
        main([str(path), "--port", "8099"])
    assert exited.value.code == 2
    with pytest.raises(SystemExit):
        main([str(tmp_path / "none.toml"), "--port", "0"])


def test_the_process_in_setup_mode_prints_the_code_and_stops_on_a_signal(tmp_path: Path) -> None:
    import json
    import os
    import signal
    import socket
    import subprocess
    import time
    import urllib.error
    import urllib.request

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])
    path = tmp_path / "station" / "station.toml"
    gateway = subprocess.Popen(
        [sys.executable, "-m", "pyrsos.gateway", str(path), "--port", str(port)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONUNBUFFERED": "1"},
        creationflags=0x200 if sys.platform == "win32" else 0,  # a group of its own, for Ctrl-Break
    )
    try:
        assert gateway.stdout is not None and gateway.stderr is not None
        code = None
        for line in gateway.stdout:
            if "Setup code:" in line:
                code = line.split("Setup code:")[1].strip()
                break
        assert code is not None
        answer = None
        for _ in range(150):  # up to about 30 s for the server
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/v1/setup/claim",
                data=json.dumps({"code": code, "name": "browser"}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=2) as r:
                    answer = json.loads(r.read())
                break
            except (urllib.error.URLError, ConnectionError) as e:
                assert not isinstance(e, urllib.error.HTTPError), e
                assert gateway.poll() is None
                time.sleep(0.2)
        assert answer is not None and answer["role"] == "operator"
        if sys.platform == "win32":
            gateway.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            gateway.send_signal(signal.SIGTERM)
        assert gateway.wait(timeout=20) == 0
        log = gateway.stderr.read()
        assert "setup mode on 127.0.0.1" in log and "claimed" in log
        assert code not in log and code.replace("-", "") not in log
        assert not path.exists()  # nothing but the client is stored before a save
        with Store(path.parent / "gateway.sqlite3") as store:
            assert store.client_by_token(token_hash(answer["token"])) is not None
    finally:
        if gateway.poll() is None:
            gateway.kill()
            gateway.wait()


def test_a_store_that_cannot_be_opened_is_said_and_ends_setup(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / STORE_NAME).write_bytes(b"not a database" * 100)
    assert asyncio.run(run(tmp_path / "station.toml")) == 1
    assert "cannot open the store" in capsys.readouterr().err
