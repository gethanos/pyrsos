# SPDX-License-Identifier: AGPL-3.0-or-later
"""An app's time on the air (decision 0168, points 17 to 23)."""

from pathlib import Path

import pytest

from pyrsos.gateway import airtime as airtime_module
from pyrsos.gateway.airtime import ALLOWED_MS, WINDOW_MS, Airtime
from pyrsos.gateway.appfile import read_app
from pyrsos.gateway.store import Store, StoreFailed
from pyrsos.link_api import RxFrame
from pyrsos.transport.runtime import Priority
from tests.manual_clock import ManualClock
from tests.sim.test_runtime_in_simulation import B
from tests.unit.gateway.test_apps import Pair, page, pair

__all__ = ["pair"]  # the fixture

MINUTE = 60_000


class Clock(ManualClock):
    """Its time of day moves with it, where it is known."""

    def advance(self, ms: int) -> None:
        super().advance(ms)
        if self.utc is not None:
            self.utc += ms // 1_000


@pytest.fixture
def store(tmp_path: Path):  # type: ignore[no-untyped-def]
    s = Store(tmp_path / "gateway.sqlite3")
    s.app_add(read_app(page()))
    yield s
    s.close()


def test_what_was_used_counts_for_an_hour(store: Store) -> None:
    clock = Clock(utc=1_800_000_000)
    air = Airtime(store, clock)
    assert air.left_ms(1) == ALLOWED_MS == 5 * MINUTE
    air.add(1, 3 * MINUTE)
    clock.advance(10 * MINUTE)
    air.add(1, MINUTE)
    assert air.left_ms(1) == MINUTE
    assert air.free_at(1, MINUTE) == clock.monotonic_ms()
    assert air.free_at(1, 4 * MINUTE) == clock.monotonic_ms() + 50 * MINUTE
    assert air.free_at(1, 5 * MINUTE) == clock.monotonic_ms() + 60 * MINUTE
    assert air.free_at(1, 5 * MINUTE + 1) is None
    clock.advance(50 * MINUTE)
    assert air.left_ms(1) == 4 * MINUTE
    air.add(1, 9 * MINUTE)  # a burst is not cut for it
    assert air.left_ms(1) == 0
    assert air.left_ms(2) == ALLOWED_MS  # each app has its own


def test_the_operator_allows_more_and_what_was_used_stays(store: Store) -> None:
    clock = Clock(utc=1_800_000_000)
    air = Airtime(store, clock)
    air.add(1, 4 * MINUTE)
    assert air.free_at(1, 7 * MINUTE) is None
    air.allow_more(1)
    assert air.left_ms(1) == 6 * MINUTE
    air.allow_more(1)
    assert air.left_ms(1) == 11 * MINUTE and air.free_at(1, 7 * MINUTE) == clock.monotonic_ms()
    clock.advance(WINDOW_MS)
    assert air.left_ms(1) == ALLOWED_MS


def test_a_restart_gives_an_app_nothing(store: Store) -> None:
    clock = Clock(utc=1_800_000_000)
    air = Airtime(store, clock)
    air.add(1, 3 * MINUTE)
    air.allow_more(1)
    later = Clock(now_ms=7, utc=1_800_000_000 + 20 * 60)
    assert Airtime(store, later).left_ms(1) == 7 * MINUTE
    later.advance(40 * MINUTE)
    assert Airtime(store, later).left_ms(1) == ALLOWED_MS
    # Without the time of day it counts as used just now, and what was allowed is over.
    unknown = Clock(utc=None)
    air = Airtime(store, unknown)
    assert air.left_ms(1) == 2 * MINUTE
    unknown.advance(59 * MINUTE)
    assert air.left_ms(1) == 2 * MINUTE
    air.add(1, MINUTE)
    assert Airtime(store, clock).left_ms(1) == 6 * MINUTE  # the unknown minute counts there too
    # A clock that went back does not free it either.
    assert Airtime(store, Clock(utc=1_700_000_000)).left_ms(1) == MINUTE
    # What is over is forgotten, and an app takes its time with it.
    much_later = Clock(utc=1_800_000_000 + 7_200)
    Airtime(store, much_later).add(1, 5)
    assert [ms for _, at, ms in store.app_air() if at is not None] == [5]
    store.app_remove(1)
    assert store.app_air() == []


def test_time_that_cannot_be_kept_counts_all_the_same(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fails(*args: object) -> None:
        raise StoreFailed("no disk")

    monkeypatch.setattr(store, "app_air_add", fails)
    air = Airtime(store, Clock(utc=1_800_000_000))
    air.add(1, MINUTE)
    assert air.left_ms(1) == 4 * MINUTE


# ------------------------------------------------------------- on the air


def used(pair: Pair, app: int = 1) -> int:
    return ALLOWED_MS - pair.a.apps.airtime.left_ms(app)


def ready(pair: Pair) -> int:
    app = pair.a.add()
    pair.b.add()
    pair.connect()
    pair.a.apps.send(app, "first", B, b"x")  # the channel is open afterwards
    pair.run(60)
    assert pair.a.outcomes() == [("first", "accepted", None)]
    return app


def planned(pair: Pair, size: int) -> int:
    [link] = pair.a.runtime.channels_to(B, pair.a.apps.get(1).profile)
    return pair.a.runtime.record_ms(link.session, link.channel, size)


def test_what_a_record_takes_is_what_was_planned_for_it(pair: Pair) -> None:
    app = ready(pair)
    before, plan = used(pair), planned(pair, 1_000)
    assert 0 < before < 5_000 < plan
    pair.a.im.send(B, "a message is not the app's")
    pair.a.apps.send(app, "k", B, bytes(1_000))
    pair.run(120)
    assert abs(used(pair) - before - plan) <= plan * 0.05
    assert used(pair) > before and pair.b.apps.airtime.left_ms(1) == ALLOWED_MS  # it answered only


def test_a_record_that_does_not_fit_waits_until_it_does(pair: Pair) -> None:
    app = ready(pair)
    a = pair.a
    a.apps.airtime.add(app, ALLOWED_MS - used(pair) - planned(pair, 1_000) + 100)
    a.told.clear()
    assert a.apps.goes_on_in_ms(app) is None
    a.apps.send(app, "k", B, bytes(1_000))
    a.apps.send(app, "small", B, b"it keeps its place")
    pair.run(30)
    assert [s[1] for s in a.outcomes()] == ["accepted", "queued", "queued"]
    wait = a.apps.goes_on_in_ms(app)
    assert wait is not None and 58 * MINUTE < wait < 60 * MINUTE
    assert ("changed", {"app": app}) in a.told
    a.im.send(B, "still here")
    pair.run(60)
    assert [m.text for _, m, _ in pair.b.store.inbox()] == ["still here"]
    pair.run(wait / 1_000 + 30)
    assert a.outcomes()[1:] == [("k", "accepted", None), ("small", "accepted", None)]
    assert a.apps.goes_on_in_ms(app) is None


def test_a_record_that_the_peer_would_not_take_has_no_time_planned(
    pair: Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = ready(pair)
    a, send = pair.a, pair.a.runtime.send_record

    def smaller(
        key: int, channel: int, data: bytes, expires_in_ms: int | None = None
    ) -> int | None:
        return send(key, channel, data, expires_in_ms) if len(data) <= 100 else None

    monkeypatch.setattr(a.runtime, "send_record", smaller)
    a.apps.airtime.add(app, ALLOWED_MS - used(pair) - planned(pair, 1_000) - 100)
    a.apps.send(app, "large", B, bytes(1_000))  # there is time for it alone
    a.apps.send(app, "small", B, b"this one fits")
    pair.run(60)
    assert a.outcomes()[1:] == [("large", "not_sent", "record_size"), ("small", "accepted", None)]
    assert a.apps.goes_on_in_ms(app) is None


def test_more_time_lets_it_go_on_at_once(pair: Pair) -> None:
    app = ready(pair)
    a = pair.a
    a.apps.airtime.add(app, ALLOWED_MS)
    a.apps.send(app, "k", B, bytes(500))
    pair.run(30)
    assert a.outcomes()[-1] == ("k", "queued", None)
    a.apps.allow_more(app)
    pair.run(60)
    assert a.outcomes()[-1] == ("k", "accepted", None) and a.apps.goes_on_in_ms(app) is None


def test_a_record_that_never_fits_is_not_sent(pair: Pair, monkeypatch: pytest.MonkeyPatch) -> None:
    app = ready(pair)
    a = pair.a
    monkeypatch.setattr(airtime_module, "ALLOWED_MS", planned(pair, 1_000) - 1)
    a.apps.send(app, "large", B, bytes(1_000))
    a.apps.send(app, "small", B, bytes(10))
    pair.run(60)
    assert a.outcomes()[1:] == [("large", "not_sent", "airtime"), ("small", "accepted", None)]


def test_repeats_that_use_up_the_time_end_the_record(pair: Pair) -> None:
    app = ready(pair)
    a = pair.a
    plan = planned(pair, 600)
    a.apps.airtime.add(app, ALLOWED_MS - used(pair) - plan - 2_000)
    on_event = pair.b.station.port.on_event
    pair.b.station.adapter.listener = lambda event: (
        None if isinstance(event, RxFrame) and len(event.data) > 60 else on_event(event)
    )  # the app's data does not arrive, everything shorter does
    a.apps.send(app, "k", B, bytes(600))
    a.apps.send(app, "next", B, bytes(300))
    pair.run(400)
    assert a.apps.airtime.left_ms(app) == 0
    [_, k, waits] = a.outcomes()
    assert k == ("k", "rejected", "airtime") and waits[1] == "queued"  # the peer knows of it
    over = used(pair)
    pair.run(300)
    assert used(pair) == over  # nothing more of the app was on the air
    a.im.send(B, "and the messages go on")
    pair.run(60)
    assert len(pair.b.store.inbox()) == 1
    pair.b.station.adapter.listener = on_event
    a.apps.allow_more(app)
    pair.run(120)
    assert a.outcomes()[-1] == ("next", "accepted", None)
    assert pair.b.got()[-1][1] == bytes(300)


def test_an_app_turned_off_while_it_waits_leaves_nothing_behind(pair: Pair) -> None:
    app = ready(pair)
    a = pair.a
    a.apps.airtime.add(app, ALLOWED_MS)
    a.apps.send(app, "k", B, bytes(500))
    pair.run(10)
    a.apps.turn(app, False)
    pair.run(10)
    assert a.outcomes()[-1] == ("k", "not_sent", "app_off")
    assert a.apps.goes_on_in_ms(app) is None


def test_messages_go_before_the_records_of_apps() -> None:
    from pyrsos.demo.__main__ import station_config
    from pyrsos.gateway.im import PYRSOS_IM

    assert station_config("DEMO1").priorities[PYRSOS_IM] is Priority.INTERACTIVE
