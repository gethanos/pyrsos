# SPDX-License-Identifier: AGPL-3.0-or-later
"""The apps that come with the gateway (decision 0172)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from pyrsos.gateway.appfile import AppFile, NotAnApp, read_app
from pyrsos.gateway.apps import AppRefused
from pyrsos.gateway.stationapps import station_apps
from pyrsos.sim import Simulation
from tests.unit.gateway.test_apps import Station, page

FITS_THE_AGPL = {
    "AGPL-3.0-or-later",
    "GPL-3.0-or-later",
    "LGPL-3.0-or-later",
    "MPL-2.0",
    "Apache-2.0",
    "BSD-2-Clause",
    "BSD-3-Clause",
    "MIT",
}


@pytest.fixture
def station(tmp_path: Path) -> Iterator[Station]:
    found = Station(Simulation(1), "QA1AA", tmp_path / "a.sqlite3")
    yield found
    found.store.close()


def ours(**changes: object) -> AppFile:
    return read_app(page(**changes), ours=True)


def test_the_apps_of_this_release() -> None:
    apps = station_apps()
    assert [a.name for a in apps] == ["Station map"]
    assert {a.licence for a in apps} <= FITS_THE_AGPL
    assert len({a.identity for a in apps}) == len({a.profile.profile_id for a in apps}) == len(apps)


def test_only_an_app_of_the_gateway_has_a_registered_number() -> None:
    assert ours(profile="0x0100").profile.profile_id == 0x0100
    with pytest.raises(NotAnApp, match="experimental"):
        read_app(page(profile="0x0100"))
    for never in ("0x0000", "0x0001"):
        with pytest.raises(NotAnApp, match="experimental"):
            ours(profile=never)


def test_an_app_of_the_gateway_is_on_from_the_start_and_stays_as_it_was_left(
    station: Station,
) -> None:
    station.apps.bring([ours()])
    (app,) = station.apps.all()
    assert app.ours and app.on
    station.apps.turn(app.id, False)
    station.store.set_app_settings(app.id, "kept")
    station.apps.bring([ours(release="2.0")])
    (app,) = station.apps.all()
    assert (app.release, app.on, app.ours) == ("2.0", False, True)
    assert station.store.app_settings(app.id) == "kept"


def test_an_operator_neither_removes_nor_replaces_it(station: Station) -> None:
    station.apps.bring([ours()])
    with pytest.raises(AppRefused, match="comes_with_the_gateway"):
        station.apps.remove(1, with_records=True)
    with pytest.raises(AppRefused, match="comes_with_the_gateway"):
        station.apps.add(read_app(page(release="9.9")), update=True)
    assert station.apps.get(1).release == ours().release


def test_the_same_app_added_from_a_file_before_becomes_the_gateways(station: Station) -> None:
    station.add(on=False)
    station.apps.bring([ours()])
    (app,) = station.apps.all()
    assert app.ours and not app.on


def test_one_that_the_gateway_has_no_longer_may_be_removed(station: Station) -> None:
    station.apps.bring([ours()])
    station.apps.bring([])
    assert not station.apps.get(1).ours
    station.apps.remove(1)
    assert station.apps.all() == []


def test_one_that_cannot_be_brought_stops_nothing(station: Station) -> None:
    station.add()
    same_number = ours(identity="00000000000000aa", name="Other")
    another_number = ours(profile="0x0101")
    third = ours(identity="00000000000000bb", name="Third", profile="0x0100")
    station.apps.bring([same_number, another_number, third])
    assert [(a.name, a.ours) for a in station.apps.all()] == [(ours().name, False), ("Third", True)]
    assert station.apps.get(1).profile == ours().profile


def test_records_that_wait_hold_back_an_update_of_the_data_format(station: Station) -> None:
    station.apps.bring([ours()])
    station.store.app_keep(1, "QB1BB", b"data", None)
    station.apps.bring([ours(release="2.0", version=2)])
    assert station.apps.get(1).release == ours().release and station.apps.get(1).ours
    station.store.app_finished(1, None)
    station.apps.bring([ours(release="2.0", version=2)])
    assert station.apps.get(1).release == "2.0"
