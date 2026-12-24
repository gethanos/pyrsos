# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the gateway says about each station (decision 0068; R2): last heard,
two-way contact apart from it, and the modem's measurement with its age, stale
when old and absent when there is none."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pyrsos.demo.__main__ import WARM_UP_MS, build
from pyrsos.gateway.api.app import LINK_STALE_S, create_app


@pytest.fixture
def two(tmp_path: Path):  # type: ignore[no-untyped-def]
    sim, (a, b) = build(tmp_path, seed=4, loss=0.0, utc_s=1_800_000_000)
    for s in (a, b):
        s.station.runtime.start()
    sim.run(until_ms=sim.now_ms + WARM_UP_MS)
    yield sim, a, b, TestClient(create_app(a.gateway))
    for s in (a, b):
        s.store.close()


def stations(http: TestClient, token: str) -> dict[str, dict]:  # type: ignore[type-arg]
    reply = http.get("/api/v1/stations", headers={"Authorization": f"Bearer {token}"})
    return {s["callsign"]: s for s in reply.json()}


def test_heard_by_beacon_only(two) -> None:  # type: ignore[no-untyped-def]
    sim, a, b, http = two
    sim.run(until_ms=sim.now_ms + 120_000)  # beacons, no session
    heard = stations(http, a.token)[b.call]
    assert heard["presence"] == "recent" and 0 <= heard["heard_age_s"] < 120
    assert heard["heard_utc"] == a.station.runtime.clock.utc_s() - heard["heard_age_s"]
    assert heard["two_way_age_s"] is None and heard["reachable"] is False  # heard is not reached
    link = heard["link"]
    assert link["source"] == "modem" and link["stale"] is False
    assert isinstance(link["snr_db"], float) and link["mode"] == 0


def test_two_way_contact_after_a_session(two) -> None:  # type: ignore[no-untyped-def]
    sim, a, b, http = two
    auth = {"Authorization": f"Bearer {a.token}"}
    http.post("/api/v1/sessions", headers=auth, json={"peer": b.call})
    sim.run(until_ms=sim.now_ms + 60_000)
    info = stations(http, a.token)[b.call]
    assert info["two_way_age_s"] is not None and info["reachable"] is True


def test_an_old_measurement_is_stale_and_a_silent_station_goes_stale(two) -> None:  # type: ignore[no-untyped-def]
    sim, a, b, http = two
    sim.run(until_ms=sim.now_ms + 120_000)
    a.station.port.drop_rx = lambda frame: True  # B falls silent at A
    sim.run(until_ms=sim.now_ms + (LINK_STALE_S + 60) * 1000)
    info = stations(http, a.token)[b.call]
    assert info["link"]["stale"] is True and info["link"]["age_s"] > LINK_STALE_S
    sim.run(until_ms=sim.now_ms + 1_200_000)  # the longest TTL of a beacon here (0129)
    info = stations(http, a.token)[b.call]
    assert info["presence"] == "stale"  # still listed, and said to be old


def test_no_measurement_means_unknown(two) -> None:  # type: ignore[no-untyped-def]
    sim, a, b, http = two
    runtime = a.station.runtime
    original = runtime.receive

    def unmeasured(
        data: bytes, snr_db: float | None = None, mode: int | None = None, at_ms: int | None = None
    ) -> None:
        original(data)  # a modem that reports nothing

    runtime.receive = unmeasured  # type: ignore[method-assign]
    sim.run(until_ms=sim.now_ms + 120_000)
    info = stations(http, a.token)[b.call]
    assert info["presence"] == "recent" and info["link"] is None  # never a made-up value
