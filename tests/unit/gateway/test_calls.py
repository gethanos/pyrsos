# SPDX-License-Identifier: AGPL-3.0-or-later
"""Calls from other stations: the operator answers, or the station by itself, and the
missed ones are kept (decision 0139)."""

import dataclasses
from pathlib import Path
from typing import Any

import pytest

from pyrsos.gateway.api.app import Dial
from pyrsos.gateway.im import PYRSOS_IM
from pyrsos.gateway.store import MissedCall, Store, StoreFailed
from pyrsos.gateway.store.migrations import MIGRATIONS
from pyrsos.gateway.store.sqlite import MISSED_CALLS
from tests.conformance.test_conformance_im import config
from tests.sim.test_runtime_in_simulation import A, B
from tests.sim_runtime import runtime_station
from tests.unit.gateway.test_api import Api

MINUTE = 60_000


class Called(Api):
    """The gateway of A, which asks its operator, and a station B that calls it."""

    def __init__(self, tmp_path: Path) -> None:
        super().__init__(tmp_path)
        assert self.gw.calls is not None
        self.gw.calls.choose(automatic=False)
        self.caller = runtime_station(self.sim, config(B)).runtime
        self.sim.run(until_ms=3 * MINUTE)  # past the silence after a start

    def ask(self, method: str, path: str, role: str = "operator", **body: Any) -> Any:
        return self.http.request(method, "/api/v1" + path, headers=self.h(role), json=body or None)

    def call(self) -> int:
        """B calls; the session of the call at A, which waits for the operator."""
        self.their_key = self.caller.connect(A, (PYRSOS_IM,))
        for _ in range(60):
            self.wait(1)
            waiting = [s for s in self.sessions() if s["state"] == "request_received"]
            if waiting:
                assert waiting[0]["peer"] == B and waiting[0]["responder"]
                return int(waiting[0]["id"])
        raise AssertionError("the call was not heard")

    def wait(self, seconds: int) -> None:
        self.sim.run(until_ms=self.sim.now_ms + seconds * 1000)

    def sessions(self) -> list[dict[str, Any]]:
        return list(self.ask("GET", "/sessions").json())

    def missed(self) -> list[tuple[str, int]]:
        return [(m["peer"], m["calls"]) for m in self.ask("GET", "/calls").json()["missed"]]


@pytest.fixture
def api(tmp_path: Path):  # type: ignore[no-untyped-def]
    a = Called(tmp_path)
    yield a
    a.store.close()


def test_the_operator_accepts_a_call(api: Called) -> None:
    key = api.call()
    assert api.ask("POST", f"/sessions/{key}/accept", "user").status_code == 403
    answered = api.ask("POST", f"/sessions/{key}/accept")
    assert answered.status_code == 202
    assert answered.json() == {"id": key, "peer": B, "state": "accepted"}
    assert api.ask("POST", f"/sessions/{key}/accept").json()["detail"] == "not_waiting"
    api.wait(60)
    assert [s["state"] for s in api.sessions()] == ["connected"]
    api.ask("DELETE", f"/sessions/{key}")
    api.wait(60)
    assert api.missed() == []
    assert api.ask("POST", "/sessions/999/accept").status_code == 404


def test_a_call_that_is_declined_is_not_missed(api: Called) -> None:
    key = api.call()
    assert api.ask("DELETE", f"/sessions/{key}").status_code == 204
    api.wait(30)
    rejected = [n for _, k, n in api.caller.notes if k == api.their_key and n.kind == "rejected"]
    assert [n.reason for n in rejected] == [4] and api.missed() == []


def test_a_call_that_nobody_answers_is_missed(api: Called) -> None:
    for calls in (1, 2):
        api.call()
        api.wait(240)
        assert api.missed() == [(B, calls)]
    assert api.ask("DELETE", f"/calls/missed/{B}", "user").status_code == 403
    assert api.ask("DELETE", f"/calls/missed/{B}").status_code == 204
    assert api.missed() == [] and api.ask("DELETE", f"/calls/missed/{B}").status_code == 404


def test_a_missed_call_is_over_once_the_two_are_connected(api: Called) -> None:
    api.call()
    api.wait(240)
    assert api.missed() == [(B, 1)]
    api.ask("POST", "/sessions", peer=B)
    api.wait(120)
    assert "connected" in [s["state"] for s in api.sessions()] and api.missed() == []


def test_a_caller_that_does_not_come_back_is_a_missed_call(api: Called) -> None:
    key = api.call()
    api.caller.disconnect(api.their_key)  # gives up just before he is answered
    api.ask("POST", f"/sessions/{key}/accept")
    api.wait(300)
    assert api.missed() == [(B, 1)]


@pytest.mark.parametrize("why", [Dial(1, 2, True), Dial(1, 1, False, True)])
def test_a_paused_station_does_not_accept(api: Called, why: Dial) -> None:
    key = api.call()
    api.gw.dial = lambda: why
    refused = api.ask("POST", f"/sessions/{key}/accept")
    assert (refused.status_code, refused.json()["detail"]) == (409, "paused")
    api.gw.dial = lambda: Dial(None, None, False)
    assert api.ask("POST", f"/sessions/{key}/accept").status_code == 202


def test_the_station_answers_by_itself_when_the_operator_wants_it(api: Called) -> None:
    assert api.ask("POST", "/calls", "user", automatic=True).status_code == 403
    assert api.ask("POST", "/calls", automatic=True).json() == {"automatic": True, "ring": False}
    api.caller.connect(A, (PYRSOS_IM,))
    api.wait(90)
    assert [s["state"] for s in api.sessions()] == ["connected"]


def test_what_the_operator_chose_holds_over_a_restart(api: Called) -> None:
    calls = api.gw.calls
    assert calls is not None and not calls.automatic
    again = dataclasses.replace(api.gw)  # its configuration would answer by itself
    api.ask("POST", "/calls", ring=True)
    assert again.runtime is not None
    again.runtime.answer_calls(True)
    later = dataclasses.replace(api.gw).calls
    assert later is not None and (later.automatic, later.ring) == (False, True)


def test_until_he_chooses_the_configuration_holds(tmp_path: Path) -> None:
    a = Api(tmp_path)
    assert a.station.runtime.cfg.auto_accept
    assert a.http.get("/api/v1/calls", headers=a.h("viewer")).json() == {
        "automatic": True,
        "ring": False,
        "missed": [],
    }
    a.store.close()


def test_a_store_that_fails_changes_nothing_and_ends_no_call(
    api: Called, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fails(*_: object) -> None:
        raise StoreFailed("disk full")

    monkeypatch.setattr(api.store, "set_answering", fails)
    assert api.ask("POST", "/calls", automatic=True).status_code == 503
    assert not api.ask("GET", "/calls").json()["automatic"]
    monkeypatch.setattr(api.store, "add_missed_call", fails)
    api.call()
    api.wait(240)
    assert [s for s in api.sessions() if s["state"] != "closed"] == []


def test_the_list_keeps_one_entry_for_each_station_and_the_newest(tmp_path: Path) -> None:
    with Store(tmp_path / "s.sqlite3") as store:
        store.add_missed_call("SV1TEU/P", 100)
        store.add_missed_call(B, None)
        store.add_missed_call("SV1TEU/P", 200)
        assert store.missed_calls() == [MissedCall("SV1TEU/P", 200, 2), MissedCall(B, None, 1)]
        for n in range(MISSED_CALLS):
            store.add_missed_call(f"T{n}", n)
        kept = store.missed_calls()
        assert len(kept) == MISSED_CALLS and kept[0].peer == f"T{MISSED_CALLS - 1}"
        assert not store.forget_missed_call(B)


def test_a_store_of_before_gets_the_new_tables(tmp_path: Path) -> None:
    path = tmp_path / "s.sqlite3"
    earlier = {n: sql for n, sql in MIGRATIONS.items() if n <= 8}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("pyrsos.gateway.store.sqlite.MIGRATIONS", earlier)
        Store(path).close()
    with Store(path) as store:
        assert store.answering() == (None, False) and store.missed_calls() == []
