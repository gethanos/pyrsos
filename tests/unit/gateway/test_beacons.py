# SPDX-License-Identifier: AGPL-3.0-or-later
"""The station's own beacons: off until the operator turns them on, and never close
together (decision 0148)."""

import asyncio
import dataclasses
import logging
from pathlib import Path
from typing import Any

import pytest

from pyrsos.codec import Beacon
from pyrsos.codec.registry import Capability
from pyrsos.codec.tlv import LinkProfiles
from pyrsos.gateway.api.app import Gateway, create_app
from pyrsos.gateway.api.auth import new_token, token_hash
from pyrsos.gateway.beacons import SHORTEST_MS
from pyrsos.gateway.clock import SystemClock
from pyrsos.gateway.config import AudioConfig, GatewayConfig, ModemConfig, RadioConfig
from pyrsos.gateway.devices import DeviceRef
from pyrsos.gateway.im import ImService
from pyrsos.gateway.logs import FaultLog
from pyrsos.gateway.store import Store, StoreFailed
from pyrsos.sim import Simulation
from pyrsos.state import BeaconConfig
from pyrsos.transport.runtime import StationRuntime
from tests.codec2 import needs_codec2
from tests.conformance.test_conformance_im import config
from tests.sim.test_runtime_in_simulation import A, B
from tests.sim_runtime import SIM, runtime_station
from tests.unit.gateway.test_api import Api
from tests.unit.gateway.test_txcontrol import SlowRadio, loop_controller

MINUTE = 60_000


class Seen:
    """The gateway of A, whose operator may turn beacons on, and B, who listens."""

    def __init__(self, tmp_path: Path) -> None:
        self.path = tmp_path / "a.sqlite3"
        self.start()

    def start(self) -> None:
        self.sim = Simulation(148)
        self.b = runtime_station(self.sim, config(B)).runtime
        self.b.start()
        beacon = BeaconConfig(
            A, Capability.DATAGRAM, 1, (LinkProfiles((SIM,)),), shortest_ms=SHORTEST_MS
        )
        self.a = runtime_station(self.sim, dataclasses.replace(config(A), beacon=beacon))
        self.store = Store(self.path)
        im = ImService(self.a.runtime, self.store)
        cfg = GatewayConfig(A, RadioConfig("sim"), self.path)
        self.gw = Gateway(cfg, self.a.runtime, self.store, im, "0", "abc")
        self.a.runtime.start()

    def choose(self, on: bool) -> None:
        self.gw.beaconing().choose(on)

    def run(self, minutes: float) -> None:
        self.sim.run(until_ms=self.sim.now_ms + int(minutes * MINUTE))

    def sent(self) -> list[int]:
        """When A's radio sent something: nothing but beacons, in these tests."""
        return [r["t"] for r in self.sim.capture.records if r["dir"] == "tx" and r["station"] == A]


@pytest.fixture
def seen(tmp_path: Path):  # type: ignore[no-untyped-def]
    s = Seen(tmp_path)
    yield s
    s.store.close()


def test_a_station_sends_none_until_the_operator_says_so(seen: Seen) -> None:
    seen.run(60)
    assert seen.sent() == [] and seen.b.presence.known(seen.b.now()) == []
    assert seen.gw.beaconing().view() == {"on": False, "waiting": False, "next_s": None}


def test_the_first_goes_out_soon_and_the_next_ones_ten_minutes_apart(seen: Seen) -> None:
    seen.choose(True)
    seen.run(4)  # the silence after a start, and less than two minutes
    assert len(seen.sent()) == 1 and seen.b.presence.recent(seen.b.now()) == [A]
    view = seen.gw.beaconing().view()
    assert view["on"] and not view["waiting"] and 6 * 60 < view["next_s"] < 17 * 60
    for _ in range(5 * 60):  # B sees the station without a break
        seen.run(1)
        assert seen.b.presence.recent(seen.b.now()) == [A]
    times = seen.sent()
    gaps = [b - a for a, b in zip(times, times[1:], strict=False)]
    assert len(gaps) > 15 and min(gaps) >= SHORTEST_MS and max(gaps) < 18 * MINUTE


def test_turning_them_off_and_on_does_not_bring_the_next_one_nearer(seen: Seen) -> None:
    seen.choose(True)
    seen.run(4)
    for _ in range(20):
        seen.choose(False)
        seen.run(0.2)
        seen.choose(True)
        seen.run(0.2)
    seen.run(20)
    times = seen.sent()
    assert len(times) >= 2 and times[1] - times[0] >= SHORTEST_MS


def test_one_that_waits_does_not_go_out_once_they_are_off(
    seen: Seen, monkeypatch: pytest.MonkeyPatch
) -> None:
    transmit = seen.a.runtime.port.transmit
    monkeypatch.setattr(seen.a.runtime.port, "transmit", lambda *_, **__: ("paused", None))
    seen.choose(True)
    seen.run(60)
    waiting = [e.frame for e in seen.a.runtime._tx]
    assert seen.gw.beaconing().view()["waiting"] and len(waiting) == 1  # not one for each time
    assert isinstance(waiting[0].body, Beacon)
    seen.choose(False)
    monkeypatch.setattr(seen.a.runtime.port, "transmit", transmit)
    seen.run(60)
    assert seen.sent() == []


def test_one_that_waited_through_a_pause_goes_out_after_it(
    seen: Seen, monkeypatch: pytest.MonkeyPatch
) -> None:
    transmit = seen.a.runtime.port.transmit
    monkeypatch.setattr(seen.a.runtime.port, "transmit", lambda *_, **__: ("paused", None))
    seen.choose(True)
    seen.run(60)
    monkeypatch.setattr(seen.a.runtime.port, "transmit", transmit)
    seen.run(1)
    assert len(seen.sent()) == 1
    seen.run(60)
    times = seen.sent()
    assert times[1] - times[0] >= SHORTEST_MS  # from when it was on the air


@pytest.mark.parametrize("how", ["the channel is busy", "the burst breaks off"])
def test_one_that_was_not_sent_is_tried_again_within_minutes(
    seen: Seen, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    runtime = seen.a.runtime
    seen.choose(True)
    if how == "the channel is busy":
        monkeypatch.setattr(runtime.port, "transmit", lambda *_, **__: ("paused", None))
        seen.run(4)
        assert seen.gw.beaconing().view()["waiting"]
        runtime._channel_busy_failed()
    else:
        monkeypatch.setattr(runtime.port, "transmit", lambda *_, **__: None)
        seen.run(4)
        runtime.transmitted(False)
    runtime._drain()
    monkeypatch.undo()
    next_s = seen.gw.beaconing().view()["next_s"]
    assert not seen.gw.beaconing().view()["waiting"] and next_s < 120
    seen.run(3)
    assert len(seen.sent()) == 1


def test_the_choice_holds_over_a_restart(seen: Seen) -> None:
    seen.choose(True)
    seen.store.close()
    seen.start()
    assert seen.gw.beaconing().view()["on"]
    seen.run(4)
    assert len(seen.sent()) == 1
    seen.choose(False)
    seen.store.close()
    seen.start()
    assert not seen.gw.beaconing().view()["on"]


def test_a_store_that_fails_changes_nothing(seen: Seen, monkeypatch: pytest.MonkeyPatch) -> None:
    def fails(sent: bool) -> None:
        raise StoreFailed("set_beacons: disk I/O error")

    monkeypatch.setattr(seen.store, "set_beacons", fails)
    with pytest.raises(StoreFailed):
        seen.choose(True)
    assert not seen.gw.beaconing().view()["on"]


def test_only_an_operator_turns_them_on(seen: Seen, caplog: pytest.LogCaptureFixture) -> None:
    from fastapi.testclient import TestClient

    http, headers = TestClient(create_app(seen.gw)), {}
    for role in ("viewer", "user", "operator"):
        token = new_token()
        seen.store.client_add(role, role, token_hash(token), None)
        headers[role] = {"Authorization": f"Bearer {token}"}

    def ask(role: str, **body: Any) -> Any:
        return http.request(
            "POST" if body else "GET", "/api/v1/beacon", headers=headers[role], json=body or None
        )

    assert ask("viewer").json() == {"on": False, "waiting": False, "next_s": None}
    assert ask("viewer", on=True).status_code == ask("user", on=True).status_code == 403
    assert ask("operator", on="yes").status_code == 422
    with caplog.at_level(logging.INFO):
        assert ask("operator", on=True).json()["on"]
        assert ask("operator", on=True).json()["on"]  # said once
        assert not ask("operator", on=False).json()["on"]
    said = [r.getMessage() for r in caplog.records if "beacons" in r.getMessage()]
    assert said == ["operator turns the station's beacons " + w for w in ("on", "off")]


def test_a_station_without_a_beacon_has_none_to_turn_on(tmp_path: Path) -> None:
    api = Api(tmp_path)
    assert api.http.get("/api/v1/beacon", headers=api.h("operator")).status_code == 503
    runtime: StationRuntime = api.station.runtime
    with pytest.raises(ValueError, match="no beacon"):
        runtime.send_beacons(True)
    api.store.close()


@needs_codec2
@pytest.mark.parametrize("qsy", [False, True])
def test_the_gateways_modem_has_a_beacon_that_is_off(tmp_path: Path, qsy: bool) -> None:
    from pyrsos.gateway.modem import StationModem  # it needs numpy

    async def go() -> None:
        clock, card = SystemClock(), DeviceRef("usb-1-2.2", "Device")
        store = Store(tmp_path / "s.sqlite3")
        modem = ModemConfig("datac", qsy=qsy)
        cfg = GatewayConfig(
            A, RadioConfig("rigctld"), tmp_path / "s", AudioConfig(card, card), modem=modem
        )
        faults = FaultLog(logging.getLogger("test"), clock.monotonic_ms)
        station = StationModem(cfg, clock, loop_controller(SlowRadio()), faults, store)
        runtime = station.runtime
        assert runtime.cfg.beacon is not None and not runtime.beacons.on
        assert runtime.cfg.beacon.shortest_ms == SHORTEST_MS == 600_000
        assert runtime.cfg.beacon.capabilities == runtime.cfg.station.capabilities
        store.close()

    asyncio.run(go())
