# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the operator says when another station asks for a QSY (decision 0170): two
stations in simulation, and the gateway of the one that is asked."""

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from pyrsos.apps.im.calling import CALLING
from pyrsos.gateway.api.app import Dial, Gateway, create_app
from pyrsos.gateway.api.auth import new_token, token_hash
from pyrsos.gateway.config import ApiConfig, GatewayConfig, RadioConfig
from pyrsos.gateway.im import ImService
from pyrsos.gateway.modem import PASSBAND_HZ
from pyrsos.gateway.moves import BANDS, Moves, is_narrow
from pyrsos.gateway.store import Store
from pyrsos.state import Phase
from tests.sim.test_qsy_runtime import QSY, TO_WORKING, WORKING, B, kinds, pair, sent
from tests.sim_runtime import DIAL_HZ, waits

MOVE_MS = waits(200_000)


class Asked:
    """A asks B for a QSY; ``http`` is the gateway of B, whose operator decides."""

    def __init__(self, path: Path) -> None:
        self.sim, self.a, self.b, self.key = pair(b_qsy=replace(QSY, asks=True))
        self.path, self.dial = path, Dial(DIAL_HZ, DIAL_HZ, False)
        self.open()
        found = self.b.runtime.session_for(self.a.runtime.sessions[self.key].session_id or 0)
        assert found is not None
        self.b_key = found.key

    def open(self) -> None:
        self.store = Store(self.path)
        cfg = GatewayConfig(B, RadioConfig("sim"), self.path, api=ApiConfig())
        im = ImService(self.b.runtime, self.store)
        self.gw = Gateway(cfg, self.b.runtime, self.store, im, "0.0.1", "abc")
        self.gw.dial = lambda: self.dial
        self.http = TestClient(create_app(self.gw))
        self.roles = {}
        for role in ("user", "operator"):
            token = new_token()
            self.store.client_add(f"{role}{token[-4:]}", role, token_hash(token), None)
            self.roles[role] = {"Authorization": f"Bearer {token}"}

    def ask(self) -> None:
        self.a.runtime.move(self.key, TO_WORKING)
        self.run(waits(12_000))

    def run(self, ms: int) -> None:
        self.sim.run(until_ms=self.sim.now_ms + ms)

    @property
    def asked_hz(self) -> list[int]:
        rows = self.http.get("/api/v1/sessions", headers=self.roles["user"]).json()
        return list(rows[0]["asked_hz"])

    def answer(self, hz: int | None, role: str = "operator") -> Any:
        url = f"/api/v1/sessions/{self.b_key}/move-answer"
        return self.http.post(url, headers=self.roles[role], json={"frequency_hz": hz})

    def choose(self, by_itself: bool, role: str = "operator") -> Any:
        body = {"by_itself": by_itself}
        return self.http.post("/api/v1/moves", headers=self.roles[role], json=body)

    @property
    def dials(self) -> tuple[int | None, int | None]:
        return self.a.runtime.dial_hz, self.b.runtime.dial_hz

    def both_connected(self) -> bool:
        phases = [s.state.phase for r in (self.a, self.b) for s in r.runtime.sessions.values()]
        return phases == [Phase.CONNECTED] * 2


@pytest.fixture
def two(tmp_path: Path) -> Iterator[Asked]:
    asked = Asked(tmp_path / "b.sqlite3")
    yield asked
    assert asked.a.port.violations == [] == asked.b.port.violations
    asked.store.close()


def test_the_operator_is_asked_and_goes(two: Asked) -> None:
    two.ask()
    assert two.asked_hz == [WORKING] and "qsy_asked" in kinds(two.b.runtime)
    assert not two.b.runtime.moving  # nothing is agreed: a tune need not wait for it
    assert two.answer(WORKING, "user").status_code == 403
    assert two.answer(WORKING + 1).json() == {"detail": "not_asked"}
    assert two.answer(WORKING).status_code == 202
    assert two.asked_hz == [] and two.answer(None).json() == {"detail": "not_asked"}
    two.run(MOVE_MS)
    assert two.dials == (WORKING, WORKING) and two.both_connected()


def test_the_operator_stays_and_the_session_goes_on(two: Asked) -> None:
    two.ask()
    assert two.answer(None).status_code == 202
    two.run(waits(30_000))
    assert "qsy_rejected" in kinds(two.a.runtime)
    assert two.dials == (DIAL_HZ, DIAL_HZ) and two.both_connected()


def test_nobody_answers_and_the_session_goes_on(two: Asked) -> None:
    two.ask()
    session = two.b.runtime.sessions[two.b_key]
    channel = session.channels.open_numbers()[0]  # type: ignore[union-attr]
    record = two.b.runtime.send_record(two.b_key, channel, b"after it")
    assert record is None  # its records wait while it is asked
    two.run(waits(150_000))
    assert "qsy_no_answer" in kinds(two.a.runtime) and "qsy_unanswered" in kinds(two.b.runtime)
    assert two.dials == (DIAL_HZ, DIAL_HZ) and two.both_connected() and two.asked_hz == []
    assert two.answer(WORKING).json() == {"detail": "not_asked"}
    assert two.b.runtime.send_record(two.b_key, channel, b"after it") is not None
    two.run(waits(60_000))
    assert [rec.data for _, _, rec in two.a.runtime.received_records] == [b"after it"]
    two.ask()  # and he may be asked again
    assert two.asked_hz == [WORKING]


@pytest.mark.parametrize("after_s", [2, 13, 16, 30, 45, 50])
def test_an_answer_is_in_time_for_about_a_minute(two: Asked, after_s: int) -> None:
    two.ask()
    two.run(waits(after_s * 1000))
    assert two.answer(WORKING).status_code == 202
    two.run(MOVE_MS)
    assert two.dials == (WORKING, WORKING) and two.both_connected()


def test_an_answer_that_comes_too_late_moves_nobody(two: Asked) -> None:
    two.ask()
    two.run(waits(62_000))
    assert two.answer(WORKING).status_code == 202  # A may still ask, for all B knows
    two.run(MOVE_MS)
    assert "qsy_too_late" in kinds(two.b.runtime) and "qsy_no_answer" in kinds(two.a.runtime)
    assert two.dials == (DIAL_HZ, DIAL_HZ) and two.both_connected()


def test_the_station_goes_by_itself_when_the_operator_lets_it(two: Asked) -> None:
    get = two.http.get("/api/v1/moves", headers=two.roles["user"])
    assert get.json() == {"available": True, "by_itself": False}
    assert two.choose(True, "user").status_code == 403
    assert two.choose(True).json() == {"available": True, "by_itself": True}
    two.b.runtime.moves_by_itself = False
    assert Moves(two.b.runtime, two.store).by_itself  # his choice is kept over a restart
    two.ask()
    assert two.asked_hz == []
    two.run(MOVE_MS)
    assert two.dials == (WORKING, WORKING) and two.both_connected()


def test_a_paused_station_does_not_say_that_it_goes(two: Asked) -> None:
    two.ask()
    two.dial = Dial(DIAL_HZ, DIAL_HZ, False, paused_by_operator=True)
    assert two.answer(WORKING).json() == {"detail": "paused"}
    assert two.asked_hz == [WORKING]
    assert two.answer(None).status_code == 202


def test_an_operator_who_ends_the_session_is_not_asked_on(two: Asked) -> None:
    two.ask()
    two.b.runtime.disconnect(two.b_key)
    assert two.asked_hz == []
    two.run(waits(90_000))
    assert not any(s.state.phase is Phase.CONNECTED for s in two.a.runtime.sessions.values())
    assert two.dials == (DIAL_HZ, DIAL_HZ)


def test_a_tune_or_a_beacon_does_not_go_out_as_an_answer(two: Asked) -> None:
    # While the operator is asked the station sends nothing of the session.
    two.ask()
    at = two.sim.now_ms
    two.run(waits(10_000))
    assert sent(two.sim, B, at) == []


def test_every_calling_frequency_lies_in_a_band_with_the_whole_signal() -> None:
    for c in CALLING:
        low, high = (c.frequency_hz + edge for edge in PASSBAND_HZ)
        assert any(a <= low and high <= b for a, b in BANDS), c
        assert is_narrow(c.frequency_hz) is c.narrow_only
