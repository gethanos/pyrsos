# SPDX-License-Identifier: AGPL-3.0-or-later
"""Newer files of the apps that an operator added (decision 0181): only where he allows it, only
on the internet, and nothing is replaced without him."""

import asyncio
import http.client
import io
import logging
import socket
from pathlib import Path
from typing import Any

import pytest

from pyrsos.gateway import newer_apps
from pyrsos.gateway.appfile import FILE_MAX, NotAnApp, is_address, read_app
from pyrsos.gateway.apps import AppRefused
from pyrsos.gateway.newer import AGAIN_MS, DAY_MS, Newer
from pyrsos.gateway.newer_apps import NewerApps, digest_of, fetch
from tests.unit.gateway.test_apps import Api, page

WHERE = "https://apps.example.org/weather.html"


class Looks:
    """An app that names an address, and a server that has ``there``."""

    def __init__(self, tmp_path: Path) -> None:
        self.api = Api(tmp_path)
        self.apps, self.now = self.api.a.apps, 5_000
        self.there: bytes | Exception = page(update=WHERE, release="1.1")
        self.asked: list[str] = []
        self.newer = NewerApps(self.apps, lambda: self.now, self.ask)
        self.api.gw.newer_apps = self.newer
        self.api.gw.newer = Newer("0.6.0", self.api.a.store, lambda: self.now, lambda: b"[]")
        self.add(update=WHERE)

    def add(self, **changes: Any) -> int:
        return self.apps.add(read_app(page(**changes))).id

    def ask(self, address: str) -> bytes:
        self.asked.append(address)
        if isinstance(self.there, Exception):
            raise self.there
        return self.there

    def allow(self, looks: bool = True, app: int = 1) -> None:
        asyncio.run(self.newer.allow(app, looks))

    def found(self, app: int = 1) -> str | None:
        file = self.newer.newer(self.apps.get(app))
        return None if file is None else file.release


@pytest.fixture
def looks(tmp_path: Path):  # type: ignore[no-untyped-def]
    with_them = Looks(tmp_path)
    yield with_them
    with_them.api.a.store.close()
    with_them.api.b.store.close()


@pytest.mark.parametrize(
    ("address", "good"),
    [
        (WHERE, True),
        ("https://raw.githubusercontent.com/a/b/main/x.html?raw=1", True),
        ("https://example.org", True),
        ("http://example.org/x.html", False),
        ("https://192.168.1.1/x.html", False),
        ("https://[::1]/x.html", False),
        ("https://localhost/x.html", False),
        ("https://example.org:8443/x.html", False),
        ("https://user@example.org/x.html", False),
        ("https://example.org/a b", False),
        ("https://example.org/a\nHost: b", False),
        ("https://example.org/x.html#part", False),
        ("https://παράδειγμα.ελ/x.html", False),  # as it is on the wire: xn--
        ("https://xn--hxajbheg2az3al.xn--jxalpdlp/x.html", True),
    ],
)
def test_what_an_app_may_name(address: str, good: bool) -> None:
    assert is_address(address) is good
    if good:
        assert read_app(page(update=address)).update == address
    else:
        with pytest.raises(NotAnApp, match="'update' is not an address"):
            read_app(page(update=address))


def test_an_address_is_text_of_some_length_or_not_there() -> None:
    assert read_app(page()).update is None
    for bad in (7, ["https://example.org"], "https://example.org/" + "x" * 200):
        with pytest.raises(NotAnApp, match="'update'"):
            read_app(page(update=bad))


def test_nobody_is_asked_before_the_operator_allows_it(looks: Looks) -> None:
    asyncio.run(looks.newer.look())
    asyncio.run(looks.newer.look_if_due())
    assert looks.asked == [] and looks.found() is None
    looks.allow()
    assert looks.asked == [WHERE] and looks.found() == "1.1"
    assert looks.apps.get(1).release == "1.0"  # nothing was replaced
    looks.allow(False)
    asyncio.run(looks.newer.look())
    assert looks.asked == [WHERE] and looks.found() is None


def test_it_looks_once_a_day_unless_that_is_turned_off(looks: Looks) -> None:
    def due() -> int:
        asyncio.run(looks.newer.look_if_due())
        return len(looks.asked)

    looks.allow()
    assert due() == 1
    looks.now += DAY_MS
    looks.there = OSError("no internet")
    assert due() == 2 == due()
    assert looks.found() == "1.1"  # what was found still holds
    looks.now += AGAIN_MS
    assert due() == 3
    looks.api.a.store.set_looks_daily(False)
    looks.now += DAY_MS
    assert due() == 3


@pytest.mark.parametrize(
    "there",
    [
        OSError("no route"),
        b"<p>not found",
        page(update=WHERE, identity="00000000000000ff"),
        b"x" * (FILE_MAX + 1),
    ],
)
def test_what_is_no_newer_file_of_the_app(looks: Looks, there: Any) -> None:
    looks.there = there
    looks.allow()
    assert looks.found() is None and looks.apps.get(1).looks


def test_the_same_file_is_not_newer(looks: Looks) -> None:
    looks.there = page(update=WHERE)
    looks.allow()
    assert looks.found() is None
    looks.there = page(update=WHERE, more="1")  # the same release, another file
    asyncio.run(looks.newer.look())
    assert looks.found() == "1.0"


def test_the_operator_gets_the_file_he_saw(looks: Looks) -> None:
    looks.allow()
    seen = digest_of(read_app(page(update=WHERE, release="1.1")))
    looks.there = page(update=WHERE, release="1.2")
    asyncio.run(looks.newer.look())
    with pytest.raises(AppRefused, match="nothing_newer"):
        looks.newer.update(1, seen)
    assert looks.apps.get(1).release == "1.0"
    updated = looks.newer.update(1, digest_of(read_app(looks.there)))
    assert (updated.release, updated.looks) == ("1.2", True) and looks.found() is None


@pytest.mark.parametrize("update", [None, "https://elsewhere.example.net/w.html"])
def test_another_address_is_asked_about_anew(looks: Looks, update: str | None) -> None:
    looks.allow()
    file = read_app(page(update=update, release="2.0"))
    updated = looks.apps.add(file, update=True)
    assert (updated.address, updated.looks) == (update, False)
    asyncio.run(looks.newer.look())
    assert looks.asked == [WHERE] and looks.found() is None


def test_an_app_that_comes_with_the_gateway_is_not_looked_for(looks: Looks) -> None:
    looks.api.a.store.app_ours(1, True)
    with pytest.raises(AppRefused, match="no_address"):
        looks.allow()
    other = looks.add(identity="00000000000000ff", profile="0x9A42")
    with pytest.raises(AppRefused, match="no_address"):
        looks.allow(app=other)
    assert looks.asked == []


def test_over_the_endpoints(looks: Looks) -> None:
    ask = looks.api.ask
    (app,) = ask("GET", "").json()
    assert (app["server"], app["looks"], app["newer"]) == ("apps.example.org", False, None)
    looks.there = page(update="https://b.example.net/w", release="1.1", author="SV2ABC")
    app = ask("PUT", "/1/looks", json={"looks": True}).json()
    digest = digest_of(read_app(looks.there))
    assert app["looks"] and app["newer"] == {
        "release": "1.1",
        "author": "SV2ABC",
        "licence": "AGPL-3.0-or-later",
        "server": "b.example.net",
        "digest": digest,
    }
    wrong = ask("POST", "/1/update", json={"digest": "0" * 64})
    assert (wrong.status_code, wrong.json()["detail"]) == (409, "nothing_newer")
    app = ask("POST", "/1/update", json={"digest": digest}).json()
    assert (app["release"], app["server"], app["looks"]) == ("1.1", "b.example.net", False)
    looks.api.gw.newer_apps = None  # the demo looks for nothing
    assert ask("GET", "").json()[0]["server"] is None
    assert ask("PUT", "/1/looks", json={"looks": True}).status_code == 404


def test_it_goes_with_the_looks_for_a_newer_pyrsos(looks: Looks) -> None:
    looks.allow()
    http, operator = looks.api.http, looks.api.headers["operator"]
    http.post("/api/v1/newer", headers=operator)
    assert len(looks.asked) == 2
    looks.now += DAY_MS
    http.get("/api/v1/newer", headers=operator)
    assert len(looks.asked) == 3


def test_every_page_hears_of_a_newer_file_once(looks: Looks) -> None:
    told: list[str] = []
    looks.allow()
    looks.apps.listeners.append(lambda kind, data: told.append(kind))
    asyncio.run(looks.newer.look())
    assert told == []
    looks.there = page(update=WHERE, release="1.2")
    asyncio.run(looks.newer.look())
    assert told == ["changed"]


# ---------------------------------------------------------------- the internet


class Server:
    """Answers each request with the next of ``answers``: a status, and where to or what."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *answers: tuple[int, str]) -> None:
        self.answers, self.got = list(answers), list[tuple[str, str, dict[str, str]]]()
        server = self

        class Connection:
            def __init__(self, host: str, timeout: float) -> None:
                self.host = host

            def request(self, method: str, path: str, headers: dict[str, str]) -> None:
                assert method == "GET"
                server.got.append((self.host, path, headers))

            def getresponse(self) -> Any:
                status, text = server.answers.pop(0)
                head = f"HTTP/1.1 {status} x\r\n"
                if status != 200:
                    head += f"Location: {text}\r\n"
                raw = (head + "Connection: close\r\n\r\n" + text).encode()

                class Sock:
                    def makefile(self, mode: str) -> io.BytesIO:
                        return io.BytesIO(raw)

                answer = http.client.HTTPResponse(Sock())  # type: ignore[arg-type]
                answer.begin()
                return answer

            def close(self) -> None: ...

        monkeypatch.setattr(newer_apps, "_Outside", Connection)


def test_the_server_learns_nothing_about_the_station(monkeypatch: pytest.MonkeyPatch) -> None:
    server = Server(monkeypatch, (302, "https://files.example.net/x?sig=1"), (200, "the file"))
    assert fetch(WHERE) == b"the file"
    assert server.got == [
        ("apps.example.org", "/weather.html", {"User-Agent": "pyrsos"}),
        ("files.example.net", "/x?sig=1", {"User-Agent": "pyrsos"}),
    ]


@pytest.mark.parametrize(
    "answers",
    [
        [(404, "")],
        [(302, "http://apps.example.org/x")],
        [(302, "https://192.168.1.1/x")],
        [(302, "/again")] * 9,
    ],
)
def test_where_it_does_not_go(monkeypatch: pytest.MonkeyPatch, answers: Any) -> None:
    server = Server(monkeypatch, *answers)
    with pytest.raises(OSError, match="answered 404|not taken|too many"):
        fetch(WHERE)
    assert len(server.got) <= newer_apps.HOPS


def test_it_never_speaks_with_the_operators_own_network(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, looks: Looks
) -> None:
    """A name on the internet may lead to a device at home: not one byte goes to it."""
    with socket.create_server(("127.0.0.1", 0)) as device:
        at = device.getsockname()
        real = socket.create_connection
        monkeypatch.setattr(socket, "create_connection", lambda *_: real(at, 5))
        with pytest.raises(OSError, match="not on the internet"):
            fetch(WHERE)
        heard, _ = device.accept()
        with heard:
            heard.settimeout(5)
            assert heard.recv(100) == b""
        looks.newer._ask = fetch
        with caplog.at_level(logging.INFO, "pyrsos.gateway"):
            looks.allow()
    assert looks.found() is None and "apps.example.org is not on the internet" in caplog.text
