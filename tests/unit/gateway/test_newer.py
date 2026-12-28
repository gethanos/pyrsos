# SPDX-License-Identifier: AGPL-3.0-or-later
"""Looking for a newer version (decisions 0149 and 0150): once a day, and never in the way."""

import asyncio
import json
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from pyrsos.gateway import newer
from pyrsos.gateway.newer import AGAIN_MS, DAY_MS, Newer
from pyrsos.gateway.store import Store
from tests.unit.gateway.test_api import Api


def releases(*tags: object) -> bytes:
    return json.dumps([{"tag_name": t} for t in tags]).encode()


class Looks:
    def __init__(self, store: Store, version: str = "0.3.0") -> None:
        self.answer: bytes | Exception = releases("v0.3.0")
        self.asked, self.now = 0, 5_000
        self.newer = Newer(version, store, lambda: self.now, self.ask)

    def ask(self) -> bytes:
        self.asked += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def due(self) -> None:
        asyncio.run(self.newer.look_if_due())

    def look(self) -> dict[str, Any]:
        asyncio.run(self.newer.look())
        return self.newer.view()


@pytest.fixture
def store(tmp_path: Path):  # type: ignore[no-untyped-def]
    with Store(tmp_path / "s.sqlite3") as s:
        yield s


def test_it_asks_nobody_once_the_operator_has_turned_it_off(store: Store) -> None:
    looks = Looks(store)
    looks.newer.look_daily(False)
    looks = Looks(store)  # after a restart too
    for _ in range(3):
        looks.due()
        looks.now += 10 * DAY_MS
    view = looks.newer.view()
    assert looks.asked == 0 and view["newer"] is None and not view["daily"] and view["answered"]


@pytest.mark.parametrize(
    ("tags", "found", "latest"),
    [
        (["v0.3.0", "v0.2.0"], False, "0.3.0"),
        (["v0.3.1", "v0.3.0"], True, "0.3.1"),
        (["v0.9.0", "v0.10.0"], True, "0.10.0"),  # by number, in any order
        (["v0.2.0"], False, "0.2.0"),  # this one is not released yet
        (["nightly", None, 7, "v0.4.0"], True, "0.4.0"),
    ],
)
def test_the_highest_version_counts(
    store: Store, tags: list[object], found: bool, latest: str
) -> None:
    looks = Looks(store)
    looks.answer = releases(*tags)
    view = looks.look()
    assert (view["newer"], view["latest"]) == (found, latest)
    assert view["notes"] == f"https://github.com/gethanos/pyrsos/releases/tag/v{latest}"


@pytest.mark.parametrize(
    "answer",
    [OSError("no route"), TimeoutError(), b"<html>", b"\xff", b"{}", b"[]", b"[1]",
     releases("v1.2.3/../x")],
)  # fmt: skip
def test_no_answer_is_no_fault(store: Store, answer: Any) -> None:
    looks = Looks(store)
    looks.answer = answer
    view = looks.look()
    assert not view["answered"] and view["newer"] is None and view["notes"] is None
    looks.answer = releases("v0.3.1")
    assert looks.look()["newer"]
    looks.answer = answer
    view = looks.look()
    assert view["newer"] and not view["answered"]  # what was found still holds


def test_a_version_that_is_not_known_is_not_called_old(store: Store) -> None:
    looks = Looks(store, "unknown")
    assert looks.look()["newer"] is None


def test_it_asks_once_a_day_without_being_told(store: Store) -> None:
    looks = Looks(store)
    assert looks.newer.view()["daily"]
    for _ in range(3):
        looks.due()
    assert looks.asked == 1
    looks.now += DAY_MS
    looks.answer = OSError("no internet")
    looks.due()
    looks.due()
    assert looks.asked == 2
    looks.now += AGAIN_MS  # offline: again after an hour
    looks.due()
    assert looks.asked == 3
    looks.newer.look_daily(False)
    looks.now += DAY_MS
    looks.due()
    assert looks.asked == 3


def test_github_learns_nothing_about_the_station(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[urllib.request.Request] = []

    class Answer:
        def __enter__(self) -> "Answer":
            return self

        def __exit__(self, *_: object) -> None: ...

        def read(self, most: int) -> bytes:
            return releases("v0.3.0")[:most]

    def urlopen(request: urllib.request.Request, timeout: float) -> Answer:
        asked.append(request)
        return Answer()

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    assert newer.latest(newer.ask_github()) == (0, 3, 0)
    (request,) = asked
    assert request.full_url == newer.RELEASES and request.data is None
    assert dict(request.header_items()) == {
        "User-agent": "pyrsos",
        "Accept": "application/vnd.github+json",
    }


def test_the_operator_asks_on_the_page(tmp_path: Path) -> None:
    api = Api(tmp_path)
    operator = api.h("operator")
    assert api.http.get("/api/v1/newer", headers=operator).status_code == 404  # the demo
    looks = Looks(api.store)
    looks.answer = releases("v0.4.0")
    api.gw.newer = looks.newer
    assert api.http.get("/api/v1/newer", headers=api.h("user")).status_code == 403
    assert api.http.get("/api/v1/newer", headers=operator).json()["newer"]
    assert api.http.post("/api/v1/newer", headers=operator).json()["latest"] == "0.4.0"
    path = "/api/v1/newer/daily"
    assert api.http.post(path, headers=operator, json={"daily": 1}).status_code == 422
    assert api.http.post(path, headers=operator, json={"daily": False}).json()["daily"] is False
    looks.now += DAY_MS
    api.http.get("/api/v1/newer", headers=operator)
    assert looks.asked == 2
    api.store.close()
