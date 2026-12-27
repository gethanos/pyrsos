# SPDX-License-Identifier: AGPL-3.0-or-later
"""The interface's help, held to what two real gateways do (decision 0062).

Each test runs the demo's two gateways in simulated time through their REST
APIs and event streams, and checks one promise of the help panel against what
actually happens, next to the words that make the promise.
"""

from importlib import resources
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pyrsos.apps.im import InboxUnavailable
from pyrsos.demo.__main__ import WARM_UP_MS, DemoStation, build
from pyrsos.gateway.api.app import create_app

HOUR_MS = 3600 * 1000
HELP = resources.files("pyrsos.gateway.ui").joinpath("index.html").read_text(encoding="utf-8")
SCRIPT = resources.files("pyrsos.gateway.ui").joinpath("app.js").read_text(encoding="utf-8")


class Two:
    def __init__(self, tmp_path: Path) -> None:
        self.sim, (self.a, self.b) = build(tmp_path, seed=11, loss=0.0, utc_s=1_800_000_000)
        self.http = {s.call: TestClient(create_app(s.gateway)) for s in (self.a, self.b)}
        for s in (self.a, self.b):
            s.station.runtime.start()
        self.run(WARM_UP_MS)

    def run(self, ms: int) -> None:
        self.sim.run(until_ms=self.sim.now_ms + ms)

    def api(self, s: DemoStation, method: str, path: str, **kw):  # type: ignore[no-untyped-def]
        headers = {"Authorization": f"Bearer {s.token}"} | kw.pop("headers", {})
        return self.http[s.call].request(method, path, headers=headers, **kw)

    def send(self, s: DemoStation, to: str, text: str, key: str) -> None:
        r = self.api(
            s,
            "POST",
            "/api/v1/messages",
            headers={"Idempotency-Key": key},
            json={"to": to, "text": text},
        )
        assert r.status_code == 202

    def outbox(self, s: DemoStation) -> list[dict]:  # type: ignore[type-arg]
        return self.api(s, "GET", "/api/v1/messages").json()["outbox"]

    def inbox(self, s: DemoStation) -> list[dict]:  # type: ignore[type-arg]
        return self.api(s, "GET", "/api/v1/messages").json()["inbox"]

    def connect(self) -> None:
        assert (
            self.api(self.a, "POST", "/api/v1/sessions", json={"peer": self.b.call}).status_code
            == 201
        )
        self.run(60_000)

    def close(self) -> None:
        for s in (self.a, self.b):
            s.store.close()


@pytest.fixture
def two(tmp_path: Path):  # type: ignore[no-untyped-def]
    t = Two(tmp_path)
    yield t
    t.close()


def test_a_message_waits_for_a_session_for_up_to_a_day(two: Two) -> None:
    """Help: "Messages written before a session opens wait for it, for up to a
    day" and "Not delivered: ... it waited longer than a day"."""
    assert "wait for it, for up to a day" in HELP and "waited longer than a day" in HELP
    two.send(two.a, two.b.call, "patience", "k1")
    two.run(24 * HOUR_MS - 5 * 60_000)  # nearly a day, never a session
    assert two.outbox(two.a)[0]["state"] == "queued"
    two.run(10 * 60_000)  # past the day: the gateway gives up, and says why
    [entry] = two.outbox(two.a)
    assert (entry["state"], entry["reason"]) == ("failed", "expired")
    two.connect()  # a session afterwards sends nothing more
    assert two.inbox(two.b) == []


def test_delivered_means_the_other_station_has_stored_it(
    two: Two, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Help: "Delivered: The other station has stored it ... it does not mean
    someone has read it yet"."""
    assert "The other station has stored it" in HELP and "does not mean someone has read it" in HELP

    # B's store cannot commit: whatever happens on the air, A never says Delivered.
    def broken(*args: object, **kwargs: object) -> bool:
        raise InboxUnavailable("disk full")

    monkeypatch.setattr(two.b.store, "commit_if_new", broken)
    two.connect()
    two.send(two.a, two.b.call, "first", "k1")
    two.run(120_000)
    assert two.outbox(two.a)[0]["state"] == "pending_retry" and two.inbox(two.b) == []
    monkeypatch.undo()  # B's store recovers: the retry is stored, and only then Delivered
    two.run(15 * 60_000)
    [entry] = two.outbox(two.a)
    assert entry["state"] == "delivered"
    assert [m["uid"] for m in two.inbox(two.b)] == [entry["uid"]]  # stored at B, once
    # Delivered is a fact about B's store, not about a person: nobody at B had the
    # interface open, and A was told Delivered all the same.
    assert two.b.events.subscriptions == []


def test_signing_out_closes_the_page_only(two: Two) -> None:
    """Help: "Signing out closes this page only. The station keeps running: its
    sessions stay open and it keeps receiving messages, which are here when you
    sign in again"."""
    assert "Signing out closes this page only. The station keeps running" in HELP
    # What the page does on sign-out: forget the token, close its stream. It asks
    # the gateway nothing, so nothing in the gateway can change because of it.
    sign_out = SCRIPT[SCRIPT.index("function signOut(") : SCRIPT.index("async function start(")]
    assert "api(" not in sign_out and "fetch(" not in sign_out
    two.connect()
    # A's operator had the page open, with its event stream ...
    with two.http[two.a.call].websocket_connect("/api/v1/events") as ws:
        ws.send_json({"token": two.a.token})
        assert ws.receive_json()["type"] == "hello"
    # ... and has signed out: no page, no stream. The station carries on.
    assert two.a.events.subscriptions == []
    two.send(two.b, two.a.call, "are you there?", "k1")
    two.run(120_000)
    assert two.outbox(two.b)[0]["state"] == "delivered"  # A received and stored it
    sessions = two.api(two.a, "GET", "/api/v1/sessions").json()
    assert [s["state"] for s in sessions] == ["connected"]  # its session stays open
    # Signing in again: the message is there.
    assert [m["text"] for m in two.inbox(two.a)] == ["are you there?"]


def test_the_page_carries_its_own_help() -> None:
    for text in ("Getting started", "How this works", "Waiting to retry"):
        assert text in HELP


def test_station_information_means_what_the_help_says(two: Two) -> None:
    """Help: "Hearing a station does not mean it hears you"; "Two-way contact";
    "Over ten minutes old it is marked stale; with no measurement it says unknown"."""
    from pyrsos.gateway.api.app import LINK_STALE_S

    assert "Hearing a station does not mean it hears you" in HELP
    assert "Over ten minutes old it is marked stale" in HELP and LINK_STALE_S == 600
    assert '"Link quality unknown"' in SCRIPT and '"{text} (stale)"' in SCRIPT
    two.run(120_000)  # beacons only
    [heard] = two.api(two.a, "GET", "/api/v1/stations").json()
    assert heard["heard_age_s"] is not None and heard["two_way_age_s"] is None  # heard, not reached
    two.connect()
    [reached] = two.api(two.a, "GET", "/api/v1/stations").json()
    assert reached["two_way_age_s"] is not None


def test_two_way_contact_is_renewed_by_answers_and_only_by_them(two: Two) -> None:
    """Help: "When a session with it was set up, or when it last answered something
    this station sent. Only an answer counts"."""
    assert "Only an answer counts" in HELP
    two.connect()
    two.run(30 * 60_000)  # a quiet session: keepalive probes are answered
    [quiet] = two.api(two.a, "GET", "/api/v1/stations").json()
    two.send(two.a, two.b.call, "still there?", "k1")
    two.run(60_000)
    [after] = two.api(two.a, "GET", "/api/v1/stations").json()
    assert after["two_way_age_s"] < 60  # the RECORD_ACK renewed it
    assert after["two_way_age_s"] <= quiet["two_way_age_s"] + 60
