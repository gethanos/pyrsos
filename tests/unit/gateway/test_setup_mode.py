# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup mode: the four checks and who may set up (decisions 0094 and 0163)."""

import asyncio
import logging
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from pyrsos.gateway.__main__ import main, run
from pyrsos.gateway.api import local
from pyrsos.gateway.api.auth import HERE
from pyrsos.gateway.api.local import is_loopback, refusal
from pyrsos.gateway.api.setup_mode import SetupMode, announce, create_setup_app
from pyrsos.gateway.logs import LOGGER
from pyrsos.gateway.station_setup import STORE_NAME
from pyrsos.gateway.store import Store

PORT = 8080
LOCAL = ("127.0.0.1", 50000)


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
def setup(store: Store, monkeypatch: pytest.MonkeyPatch) -> SetupMode:
    # The test client's connections are nobody's.
    monkeypatch.setattr(local, "of_this_user", lambda caller, port: True)
    return SetupMode(store, PORT)


def http(
    setup: SetupMode, client: tuple[str, int] = LOCAL, host: str = "127.0.0.1:8080"
) -> TestClient:
    return TestClient(create_setup_app(setup), base_url=f"http://{host}", client=client)


def ask(c: TestClient, **headers: str) -> Any:
    return c.post("/api/v1/local", headers=headers)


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
        r = ask(c)
        assert (r.status_code, r.json()) == (403, {"detail": "setup_local_only"})
        assert c.get("/api/v1/setup/radios").status_code == 403
    assert ask(http(setup), **{"X-Forwarded-For": "1.2.3.4"}).status_code == 403
    assert ask(http(setup), Origin="http://evil.example").status_code == 403
    assert sum(line.startswith("setup: refused") for line in logged) == 2
    assert sum(line.startswith("setup: no sign-in") for line in logged) == 4


def test_no_cors_headers_and_json_only(setup: SetupMode) -> None:
    c = http(setup)
    r = c.options(
        "/api/v1/setup/check",
        headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert "access-control-allow-origin" not in r.headers
    signed_in = {"Authorization": f"Bearer {ask(c).json()['token']}"}
    form = c.post("/api/v1/setup/check", data={"device": "x"}, headers=signed_in)
    assert (form.status_code, form.json()) == (415, {"detail": "json_required"})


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


# ------------------------------------------------------------------ who sets up


def test_the_user_at_this_computer_sets_up_without_a_code(setup: SetupMode, store: Store) -> None:
    c = http(setup)
    assert c.get("/api/v1/setup/options").status_code == 401  # a token, though one for the asking
    token = ask(c).json()["token"]
    signed_in = {"Authorization": f"Bearer {token}"}
    assert c.get("/api/v1/setup/options", headers=signed_in).status_code == 200
    assert store.client_by_name(HERE)[1:] == (HERE, "operator")
    assert token not in str(store.db.execute("SELECT * FROM api_client").fetchall())
    # The token is this run's: the next one gives another.
    assert ask(http(SetupMode(store, PORT))).json()["token"] != token


def test_another_user_of_this_computer_does_not_set_up(
    setup: SetupMode, monkeypatch: pytest.MonkeyPatch, logged: list[str]
) -> None:
    monkeypatch.setattr(local, "of_this_user", lambda caller, port: False)
    r = ask(http(setup))
    assert (r.status_code, r.json()) == (403, {"detail": "setup_local_only"})
    assert any("another user" in line for line in logged)


def test_the_token_is_not_logged(setup: SetupMode, logged: list[str]) -> None:
    token = ask(http(setup)).json()["token"]
    assert not any(token in line for line in logged)


def test_the_announcement_names_the_address_and_the_tunnel(setup: SetupMode) -> None:
    text = announce(setup, "hamrasp", "station.toml")
    assert "http://127.0.0.1:8080/" in text and "code" not in text
    assert "ssh -L 8080:127.0.0.1:8080 hamrasp" in text
    assert "python -m pyrsos.gateway.setup station.toml" in text  # the other way (0094, 8)
    assert "not finished" not in text


# --------------------------------------------- when the gateway enters setup mode


def test_a_missing_station_file_starts_setup_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import pyrsos.gateway.__main__ as gateway

    seen: list[tuple[Path, int]] = []

    async def fake_setup(path: Path, port: int, opens: Any) -> int:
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

    async def no_setup(path: Path, port: int, opens: Any) -> int:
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


def test_the_process_in_setup_mode_signs_in_and_stops_on_a_signal(tmp_path: Path) -> None:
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
        assert gateway.stderr is not None
        answer = None
        for _ in range(150):  # up to about 30 s for the server
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/v1/local", data=b"", method="POST"
            )
            try:
                with urllib.request.urlopen(request, timeout=2) as r:
                    answer = json.loads(r.read())
                break
            except (urllib.error.URLError, ConnectionError) as e:
                assert not isinstance(e, urllib.error.HTTPError), e
                assert gateway.poll() is None
                time.sleep(0.2)
        assert answer is not None and answer["token"].startswith("pyr_")
        if sys.platform == "win32":
            gateway.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            gateway.send_signal(signal.SIGTERM)
        assert gateway.wait(timeout=20) == 0
        log = gateway.stderr.read()
        assert "setup mode on 127.0.0.1" in log and answer["token"] not in log
        assert not path.exists()  # nothing of the station is stored before a save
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
