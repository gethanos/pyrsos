# SPDX-License-Identifier: AGPL-3.0-or-later
"""The gateway's events and their WebSocket stream (spec 13.2; decision 0056; T5.6)."""

import asyncio
import logging
import random
import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from pyrsos.gateway import events as events_module
from pyrsos.gateway.api.app import Gateway, create_app
from pyrsos.gateway.api.auth import Client, new_token, token_hash
from pyrsos.gateway.config import GatewayConfig, RadioConfig
from pyrsos.gateway.events import EventBus
from pyrsos.gateway.im import PYRSOS_IM, ImService
from pyrsos.gateway.logs import FaultLog
from pyrsos.gateway.store import Store
from pyrsos.sim import Simulation
from tests.conformance.test_conformance_im import config
from tests.sim.test_runtime_in_simulation import A, B
from tests.sim_runtime import runtime_station

VIEWER, USER = Client(1, "v", "viewer"), Client(2, "u", "user")
# Spec 13.2's event names; message.received is the inbox's counterpart.
SPEC = re.compile(
    r"station\.\w+|session\.\w+|record\.\w+|radio\.\w+|link\.metrics"
    r"|message\.(queued|sending|delivered|failed|pending_retry|received)"
)


# --------------------------------------------------------------- the bus


def test_sequence_kept_events_and_resuming() -> None:
    bus = EventBus(lambda: 1_800_000_000, keep=3)
    for n in range(5):
        bus.publish("station.heard", {"n": n})
    assert bus.seq == 5 and [e.seq for e in bus.kept] == [3, 4, 5]
    assert bus.kept[0].json() == {
        "seq": 3,
        "type": "station.heard",
        "data": {"n": 2},
        "time": 1_800_000_000,
    }
    run = bus.run
    assert [e.seq for e in bus.since(3, VIEWER, run) or []] == [4, 5]  # "since" is exclusive
    assert bus.since(2, VIEWER, run) is not None and bus.since(1, VIEWER, run) is None  # 2 is gone
    assert bus.since(5, VIEWER, run) == []
    assert bus.since(9, VIEWER, run) is None  # ahead of this run: from an earlier one
    assert bus.since(3, VIEWER, "another-run") is None and bus.since(3, VIEWER) is None
    assert EventBus().run != run  # each run of the gateway has its own identifier
    assert EventBus().publish("link.metrics", {}).json() == {
        "seq": 1,
        "type": "link.metrics",
        "data": {},
    }
    with pytest.raises(ValueError, match="unknown event family"):
        bus.publish("ptt.keyed", {})


def test_what_each_role_sees() -> None:
    bus = EventBus()
    station = bus.publish("station.heard", {})
    message = bus.publish("message.delivered", {})
    record = bus.publish("record.accepted", {})
    assert (
        station.visible_to(VIEWER)
        and not message.visible_to(VIEWER)
        and not record.visible_to(VIEWER)
    )
    assert all(e.visible_to(USER) for e in (station, message, record))
    assert [e.type for e in bus.since(0, VIEWER, bus.run) or []] == ["station.heard"]


def test_a_slow_client_is_cut_off_and_a_gone_one_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(events_module, "QUEUE", 2)
    loop = asyncio.new_event_loop()
    bus = EventBus()
    sub = bus.subscribe(USER, loop)
    for _ in range(3):
        bus.publish("message.queued", {})
    loop.run_until_complete(asyncio.sleep(0))  # deliver what was handed over
    assert sub.too_slow and sub.queue.qsize() == 2
    loop.close()
    bus.publish("message.queued", {})  # its loop is closed: the subscription goes
    assert bus.subscriptions == []
    bus.unsubscribe(sub)  # twice is harmless


# ------------------------------------------------- the sources, end to end


class Pair:
    def __init__(self, tmp_path: Path) -> None:
        self.sim = Simulation(101)
        self.a = runtime_station(self.sim, config(A))
        self.b = runtime_station(self.sim, config(B))
        self.store_a, self.store_b = Store(tmp_path / "a.sqlite3"), Store(tmp_path / "b.sqlite3")
        self.im_a = ImService(self.a.runtime, self.store_a, randbits=random.Random(5).getrandbits)
        self.im_b = ImService(self.b.runtime, self.store_b, randbits=random.Random(6).getrandbits)
        self.faults = FaultLog(
            logging.getLogger("pyrsos.test.events"), self.a.adapter.clock.monotonic_ms
        )
        self.bus_a, self.bus_b = EventBus(), EventBus()
        self.bus_a.attach(self.a.runtime, self.im_a, self.faults)
        self.bus_b.attach(self.b.runtime, self.im_b)
        cfg = GatewayConfig(A, RadioConfig("sim"), tmp_path / "a.sqlite3")
        self.gw = Gateway(cfg, self.a.runtime, self.store_a, self.im_a, events=self.bus_a)
        self.http = TestClient(create_app(self.gw))
        self.a.runtime.start()
        self.b.runtime.start()
        self.sim.run(until_ms=130_000)

    def token(self, role: str) -> str:
        token = new_token()
        self.store_a.client_add(role, role, token_hash(token), None)
        return token

    def exchange(self) -> None:
        self.a.runtime.connect(B, (PYRSOS_IM,))
        self.sim.run(until_ms=self.sim.now_ms + 60_000)
        self.im_a.send(B, "ΓΕΙΑ 73")
        self.sim.run(until_ms=self.sim.now_ms + 120_000)

    def close(self) -> None:
        self.store_a.close()
        self.store_b.close()


@pytest.fixture
def pair(tmp_path: Path):  # type: ignore[no-untyped-def]
    p = Pair(tmp_path)
    yield p
    p.close()


def test_a_message_exchange_produces_the_events_of_spec_13_2(pair: Pair) -> None:
    pair.exchange()
    pair.faults.fault("radio", "CAT does not answer")
    pair.sim.run(until_ms=pair.sim.now_ms + 5_000)
    pair.faults.clear("radio")
    pair.bus_a.link_metrics(7.5, 1, "good")
    a = [e.type for e in pair.bus_a.kept]
    for expected in (
        "station.heard",
        "session.connected",
        "session.channel_open",
        "message.queued",
        "message.sending",
        "message.delivered",
        "record.accepted",
        "radio.fault",
        "radio.recovered",
        "link.metrics",
    ):
        assert expected in a, expected
    assert a.index("message.queued") < a.index("message.sending") < a.index("message.delivered")
    received = [e for e in pair.bus_b.kept if e.type == "message.received"]
    assert (
        len(received) == 1
        and received[0].data["from"] == A
        and received[0].data["text"] == "ΓΕΙΑ 73"
    )
    assert all(SPEC.fullmatch(e.type) for e in [*pair.bus_a.kept, *pair.bus_b.kept])
    heard = next(e for e in pair.bus_a.kept if e.type == "station.heard")
    assert heard.data["callsign"] == B and heard.data["presence"] == "recent"
    delivered = next(e for e in pair.bus_a.kept if e.type == "message.delivered")
    assert delivered.data["to"] == B and len(delivered.data["uid"]) == 16


# ------------------------------------------------------------- the stream


def receive_until(ws: Any, kind: str, limit: int = 200) -> list[dict[str, Any]]:
    got = []
    for _ in range(limit):
        got.append(ws.receive_json())
        if got[-1]["type"] == kind:
            return got
    raise AssertionError(f"no {kind} in {[g['type'] for g in got]}")


def test_the_stream_needs_a_token_in_its_first_message(pair: Pair) -> None:
    for first in ({}, {"token": "pyr_wrong"}, {"token": 7}, ["token"]):
        with pair.http.websocket_connect("/api/v1/events") as ws:
            ws.send_json(first)
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            assert closed.value.code == 4401
    with pair.http.websocket_connect("/api/v1/events") as ws:
        ws.send_text("not json")
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == 4401


def test_live_events_filtered_by_role(pair: Pair) -> None:
    viewer, user = pair.token("viewer"), pair.token("user")
    with (
        pair.http.websocket_connect("/api/v1/events") as vs,
        pair.http.websocket_connect("/api/v1/events") as us,
    ):
        vs.send_json({"token": viewer})
        us.send_json({"token": user})
        assert vs.receive_json() == {
            "type": "hello",
            "run": pair.bus_a.run,
            "seq": 0,
            "role": "viewer",
        }
        assert us.receive_json()["role"] == "user"
        vs.send_json({"transmit": True})  # what a client says is never acted on
        pair.exchange()
        user_types = [e["type"] for e in receive_until(us, "message.delivered")]
        assert "message.queued" in user_types and "session.connected" in user_types
        viewer_types = [e["type"] for e in receive_until(vs, "session.channel_open")]
        assert not any(t.startswith(("message.", "record.")) for t in viewer_types)


def test_reconnecting_with_run_and_since(pair: Pair) -> None:
    user = pair.token("user")
    pair.exchange()
    total = pair.bus_a.seq
    with pair.http.websocket_connect("/api/v1/events") as ws:
        ws.send_json({"token": user, "run": pair.bus_a.run, "since": total - 3})
        assert ws.receive_json()["type"] == "hello"
        missed = [ws.receive_json()["seq"] for _ in range(3)]
        assert missed == [total - 2, total - 1, total]  # exactly what came after "since"
    pair.bus_a.kept.clear()  # what it missed is no longer kept
    pair.bus_a.publish("station.heard", {})
    with pair.http.websocket_connect("/api/v1/events") as ws:
        ws.send_json({"token": user, "run": pair.bus_a.run, "since": 1})
        ws.receive_json()
        assert ws.receive_json() == {"type": "resync", "seq": total + 1}


def test_a_resume_across_a_gateway_restart_resynchronises(pair: Pair) -> None:
    # The browser saw event 500 of the previous run; the restarted gateway has
    # published only a few. Without the run identifier it would wait for event
    # 501 and silently miss everything that changed (decision 0058).
    user = pair.token("user")
    old_run = pair.bus_a.run
    pair.gw.events = EventBus()  # the gateway restarted: a new run, numbering from 1
    pair.gw.events.publish("station.heard", {"callsign": B})
    for since, run in ((500, old_run), (0, old_run), (1, None)):
        with pair.http.websocket_connect("/api/v1/events") as ws:
            ws.send_json({"token": user, "since": since} | ({"run": run} if run else {}))
            hello = ws.receive_json()
            assert hello["run"] == pair.gw.events.run != old_run
            assert ws.receive_json() == {"type": "resync", "seq": 1}


def test_nothing_reaches_a_connection_before_it_authenticates(
    pair: Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pyrsos.gateway.api import app as app_module

    monkeypatch.setattr(app_module, "AUTH_TIMEOUT_S", 0.5)
    with pair.http.websocket_connect("/api/v1/events") as ws:
        pair.bus_a.publish("station.heard", {"callsign": B})  # while it says nothing
        assert pair.bus_a.subscriptions == []  # no subscription without a token
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()  # the only thing it ever receives is the close
        assert closed.value.code == 4401


def test_a_client_that_cannot_keep_up_is_disconnected(
    pair: Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(events_module, "QUEUE", 3)
    user = pair.token("user")
    with pair.http.websocket_connect("/api/v1/events") as ws:
        ws.send_json({"token": user})
        ws.receive_json()
        sub = pair.bus_a.subscriptions[0]
        sub.too_slow = True  # as if its queue had filled
        with pytest.raises(WebSocketDisconnect) as closed:
            for _ in range(20):
                ws.receive_json()
        assert closed.value.code == 4008


def test_what_is_not_published(pair: Pair) -> None:
    from pyrsos.apps.im.inbox import Received
    from pyrsos.transport.runtime import RecordResult

    before = pair.bus_a.seq
    pair.bus_a._session(pair.a.runtime, None, "channel_busy")  # station-wide: not a session event
    pair.bus_a._received(Received(B, None, "rejected", 0x10))  # a rejection shows nothing new
    assert pair.bus_a.seq == before
    pair.bus_a._record(RecordResult(1, 1, 0, "rejected", 0x12))
    assert pair.bus_a.kept[-1].data == {"session": 1, "channel": 1, "record_id": 0, "reason": 0x12}


def test_link_metrics_are_published_at_most_every_two_seconds_per_mode() -> None:
    now = [0]
    bus = EventBus(monotonic_ms=lambda: now[0])
    for t, mode in ((0, 1), (500, 1), (1_900, 1), (2_000, 1), (2_100, 2), (2_200, 2)):
        now[0] = t
        bus.link_metrics(7.04, mode)
    assert [(e.data["mode"], e.data["snr_db"]) for e in bus.kept] == [(1, 7.0), (1, 7.0), (2, 7.0)]
    bus.link_metrics(None, 2)  # the same mode within two seconds: not again
    assert len(bus.kept) == 3
