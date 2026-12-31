# SPDX-License-Identifier: AGPL-3.0-or-later
"""The demo's two gateways, end to end through their APIs, in simulated time
(T5.7; decision 0059). The browser test does the same through the interface."""

import re
from importlib import resources
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pyrsos.demo.__main__ import CALLS, WARM_UP_MS, build, main
from pyrsos.gateway.api.app import create_app
from pyrsos.gateway.appfile import read_app

MAP = Path(str(resources.files("pyrsos.gateway.stationapps").joinpath("station-map.html")))
EXAMPLE = Path(str(resources.files("pyrsos.demo").joinpath("weather-report.html")))


def test_two_gateways_talk_through_their_apis(tmp_path: Path) -> None:
    sim, (a, b) = build(tmp_path, seed=7, loss=0.1, utc_s=1_800_000_000)
    http_a, http_b = TestClient(create_app(a.gateway)), TestClient(create_app(b.gateway))
    auth_a = {"Authorization": f"Bearer {a.token}"}
    auth_b = {"Authorization": f"Bearer {b.token}"}
    for s in (a, b):
        s.station.runtime.start()
    sim.run(until_ms=sim.now_ms + WARM_UP_MS)
    # A writes before any session exists; the message waits.
    sent = http_a.post(
        "/api/v1/messages",
        headers=auth_a | {"Idempotency-Key": "1"},
        json={"to": b.call, "text": "Καλησπέρα, copy?"},
    )
    assert sent.status_code == 202 and sent.json()["state"] == "queued"
    assert http_a.post("/api/v1/sessions", headers=auth_a, json={"peer": b.call}).status_code == 201
    sim.run(until_ms=sim.now_ms + 300_000)
    [out] = http_a.get("/api/v1/messages", headers=auth_a).json()["outbox"]
    assert out["state"] == "delivered"
    [got] = http_b.get("/api/v1/messages", headers=auth_b).json()["inbox"]
    assert (got["from"], got["text"], got["uid"]) == (a.call, "Καλησπέρα, copy?", out["uid"])
    stations = http_b.get("/api/v1/stations", headers=auth_b).json()
    assert [s["callsign"] for s in stations] == [a.call]
    assert [x.call for x in (a, b)] == list(CALLS)
    for s in (a, b):
        s.store.close()


def test_every_run_has_new_tokens_and_the_old_ones_stop_working(tmp_path: Path) -> None:
    _, first = build(tmp_path, seed=1, loss=0.0)
    old = first[0].token
    for s in first:
        s.store.close()
    _, second = build(tmp_path, seed=1, loss=0.0)
    http = TestClient(create_app(second[0].gateway))
    assert http.get("/api/v1/status", headers={"Authorization": f"Bearer {old}"}).status_code == 401
    assert (
        http.get(
            "/api/v1/status", headers={"Authorization": f"Bearer {second[0].token}"}
        ).status_code
        == 200
    )
    for s in second:
        s.store.close()


def test_the_loss_is_bounded() -> None:
    import asyncio

    with pytest.raises(SystemExit):
        asyncio.run(main(["--loss", "0.9"]))


def test_the_simulator_keeps_up_with_the_clock() -> None:
    import asyncio

    from pyrsos.demo.__main__ import run_realtime
    from pyrsos.gateway.clock import SystemClock
    from pyrsos.sim import Simulation

    class Clock(SystemClock):
        t = 0

        def monotonic_ms(self) -> int:
            Clock.t += 500  # half a second passes between readings
            return Clock.t

    async def go() -> int:
        sim, stop = Simulation(1), asyncio.Event()
        task = asyncio.create_task(run_realtime(sim, stop, Clock()))
        await asyncio.sleep(0.2)
        stop.set()
        await task
        return sim.now_ms

    assert asyncio.run(go()) >= 1_000  # several readings: simulated time followed them
    real = SystemClock()
    assert real.monotonic_ms() >= 0 and (real.utc_s() or 0) > 1_700_000_000


def test_after_the_warm_up_the_stations_show_real_time_and_beacon(tmp_path: Path) -> None:
    # The warm-up moves the simulated clocks on at once; they start that much in
    # the past, so the times the stations write are the real time (decision 0060).
    real = 1_800_000_000
    sim, stations = build(tmp_path, seed=3, loss=0.0, utc_s=real)
    for s in stations:
        assert s.station.runtime.cfg.beacons_on and s.station.runtime.cfg.beacon is not None
        s.station.runtime.start()
    sim.run(until_ms=sim.now_ms + WARM_UP_MS)
    for s in stations:
        assert s.station.runtime.clock.utc_s() == real
    sim.run(until_ms=sim.now_ms + 200_000)  # beacons: each hears the other without a session
    a, b = stations
    assert b.call in a.station.runtime.presence.recent(a.station.runtime.now())
    assert a.call in b.station.runtime.presence.recent(b.station.runtime.now())
    assert all(not s.station.runtime.sessions for s in stations)
    for s in stations:
        s.store.close()


def test_fresh_removes_only_the_demos_own_stores(tmp_path: Path) -> None:
    from pyrsos.demo.__main__ import reset, store_files

    _, stations = build(tmp_path, seed=1, loss=0.0)
    for s in stations:
        s.store.close()
    keep = tmp_path / "notes.txt"
    keep.write_text("mine")
    (tmp_path / "other.sqlite3").write_bytes(b"x")
    assert all(store_files(tmp_path, c)[0].is_file() for c in CALLS)
    assert reset(tmp_path) >= 2
    assert not any(p.exists() for c in CALLS for p in store_files(tmp_path, c))
    assert keep.read_text() == "mine" and (tmp_path / "other.sqlite3").exists()
    assert reset(tmp_path) == 0


def test_the_demo_says_which_stores_it_uses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import uvicorn

    async def serve(self: object) -> None:  # no servers: only the start-up messages
        return None

    monkeypatch.setattr(uvicorn.Server, "serve", serve)
    asyncio.run(main(["--data", str(tmp_path), "--port", "18999"]))
    assert f"Stores in {tmp_path.resolve()}: new." in capsys.readouterr().out
    asyncio.run(main(["--data", str(tmp_path), "--port", "18999"]))
    assert "reopened, with the conversations of earlier runs" in capsys.readouterr().out
    asyncio.run(main(["--data", str(tmp_path), "--port", "18999", "--fresh"]))
    assert ": new." in capsys.readouterr().out


def test_the_demo_reports_link_metrics(tmp_path: Path) -> None:
    sim, (a, b) = build(tmp_path, seed=9, loss=0.0, utc_s=1_800_000_000)
    for s in (a, b):
        s.station.runtime.start()
    sim.run(until_ms=sim.now_ms + WARM_UP_MS + 200_000)  # beacons are heard
    metrics = [e for e in a.events.kept if e.type == "link.metrics"]
    assert metrics and set(metrics[0].data) == {"snr_db", "mode", "quality"}
    for s in (a, b):
        s.store.close()


def test_a_reopened_demo_never_reuses_a_message_uid(tmp_path: Path) -> None:
    # Decision 0082: with the same seed and the same stores, a second run used to
    # draw the same UIDs again, and its first message collided with the first one
    # of the earlier run (a 500 on send). UIDs now come from the secure generator.
    _, first = build(tmp_path, seed=1, loss=0.0)
    before = first[0].im.outbox.submit("DEMO2", "first run")
    for s in first:
        s.store.close()
    _, second = build(tmp_path, seed=1, loss=0.0)
    http = TestClient(create_app(second[0].gateway))
    headers = {"Authorization": f"Bearer {second[0].token}", "Idempotency-Key": "again"}
    sent = http.post("/api/v1/messages", headers=headers, json={"to": "DEMO2", "text": "second"})
    assert sent.status_code == 202 and int(sent.json()["uid"], 16) != before
    for s in second:
        s.store.close()


def test_the_example_app_is_there_from_the_start_until_it_is_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def apps() -> list[list[tuple[str, str, bool]]]:
        _, stations = build(tmp_path, seed=1, loss=0.0)
        found = [[(a.name, a.release, a.on) for a in s.store.apps()] for s in stations]
        for s in stations:
            s.store.close()
        return found

    release = read_app(EXAMPLE.read_bytes()).release
    others = [("Station map", read_app(MAP.read_bytes()).release, True)]
    here = [("Weather report", release, True), *others]
    assert apps() == [here, here]
    _, (a, b) = build(tmp_path, seed=1, loss=0.0)
    assert a.gateway.apps is not None and b.gateway.apps is not None
    a.gateway.apps.remove(1)
    b.gateway.apps.turn(1, False)
    for s in (a, b):
        s.store.close()
    assert apps() == [
        others,
        [("Weather report", release, False), *others],
    ]  # as the operator left it
    text = EXAMPLE.read_text(encoding="utf-8").replace(f'"release": "{release}"', '"release": "9"')
    (tmp_path / "weather-report.html").write_text(text, encoding="utf-8")
    files = resources.files
    monkeypatch.setattr(resources, "files", lambda p: tmp_path if p == "pyrsos.demo" else files(p))
    assert apps() == [others, [("Weather report", "9", False), *others]]


def test_the_example_app_has_the_colours_of_the_page() -> None:
    style = resources.files("pyrsos.gateway.ui").joinpath("app.css").read_text(encoding="utf-8")
    named = re.compile(r"--[\w-]+:\s*(#[0-9a-f]+|rgba\([^)]+\))")
    colours = named.findall(EXAMPLE.read_text(encoding="utf-8"))
    assert len(colours) == 18 and set(colours) <= set(named.findall(style))
