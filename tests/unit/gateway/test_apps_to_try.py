# SPDX-License-Identifier: AGPL-3.0-or-later
"""The apps in the folder ``apps``, for operators to download."""

import json
import re
import shutil
import subprocess
import tomllib
from importlib import resources
from pathlib import Path

import pytest

from pyrsos.codec import ProfileRef
from pyrsos.codec.registry import AppProfileId
from pyrsos.gateway.appbox import boxed
from pyrsos.gateway.appfile import NotAnApp, read_app
from pyrsos.gateway.apps import AppRefused
from pyrsos.gateway.registered import REGISTERED
from pyrsos.gateway.stationapps import station_apps
from tests.unit.gateway.test_apps import Station, page
from tests.unit.gateway.test_apps_guide import smallest_app
from tests.unit.gateway.test_station_apps import station as station

ROOT = Path(__file__).parents[3]
FOLDER = ROOT / "apps"


def test_each_can_be_added_and_is_in_the_list() -> None:
    files = sorted(FOLDER.glob("*.html"))
    listed = (FOLDER / "README.md").read_text(encoding="utf-8")
    assert files
    for file in files:
        app = read_app(file.read_bytes())
        assert boxed(app.page)
        assert f"[{app.name}]({file.name})" in listed
        assert f"SPDX-License-Identifier: {app.licence}" in app.page


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_an_app_has_every_text_in_each_language(tmp_path: Path) -> None:
    weather = resources.files("pyrsos.demo").joinpath("weather-report.html").read_text("utf-8")
    shown = [a.page for a in station_apps()] + [weather]
    shown += [f.read_text(encoding="utf-8") for f in sorted(FOLDER.glob("*.html"))]
    for one in shown:
        lines = one.replace("\r\n", "\n")  # as Git may write them on Windows
        [texts] = re.findall(r"^const TEXTS = (\{.*?^\} *\});$", lines, flags=re.M | re.S)
        path = tmp_path / "texts.js"
        path.write_text(f"console.log(JSON.stringify({texts}))", encoding="utf-8")
        run = subprocess.run(["node", str(path)], capture_output=True, encoding="utf-8", check=True)
        known = json.loads(run.stdout)
        assert known.keys() == {"el", "es"} and known["el"].keys() == known["es"].keys()
        for texts_of in known.values():
            for english, text in texts_of.items():
                assert set(re.findall(r"\{\w+\}", text)) == set(re.findall(r"\{\w+\}", english)), (
                    text
                )


def test_no_two_apps_of_the_repository_have_the_same_number() -> None:
    weather = resources.files("pyrsos.demo").joinpath("weather-report.html").read_bytes()
    others = [f.read_bytes() for f in FOLDER.glob("*.html")]
    apps = [*station_apps(), *map(read_app, [weather, smallest_app(), *others])]
    assert len({a.profile.profile_id for a in apps}) == len(apps)
    assert len({a.identity for a in apps}) == len(apps)


def test_the_registry_the_gateway_and_the_files_agree() -> None:
    entries = tomllib.loads((ROOT / "docs/registry/app-profiles.toml").read_text(encoding="utf-8"))
    apps = {p["id"]: p for p in entries["profile"] if "identity" in p}
    assert {i: bytes.fromhex(p["identity"]) for i, p in apps.items()} == REGISTERED
    for number, entry in apps.items():
        app = read_app((ROOT / entry["implementation"]).read_bytes())
        assert app.profile == ProfileRef(number, entry["version"])
        assert (app.name, app.identity.hex()) == (entry["name"], entry["identity"])
        text = (ROOT / entry["definition"]).read_text(encoding="utf-8")
        title = f"# Application profile 0x{number:04X} v{entry['version']}: {entry['name']}\n"
        assert title in text and f"`{entry['identity']}`" in text


def test_a_registered_number_is_only_for_its_app(station: Station) -> None:
    def refused(number: str, identity: str) -> str:
        with pytest.raises(AppRefused) as e:
            station.apps.add(read_app(page(profile=number, identity=identity)))
        return e.value.code

    weather = REGISTERED[AppProfileId.WEATHER_REPORT].hex()
    assert refused("0x0100", "00000000000000aa") == "not_registered"
    assert refused("0x0100", REGISTERED[AppProfileId.FOUR_IN_A_ROW].hex()) == "not_registered"
    assert refused("0x7FFF", weather) == "not_registered"  # nobody has it
    for never in ("0x0000", "0x0001", "0x00FF"):
        with pytest.raises(NotAnApp, match="not a number for an app"):
            read_app(page(profile=never))
    assert station.apps.add(read_app(page(profile="0x0100", identity=weather))).id == 1


def test_an_experimental_app_becomes_a_registered_one_by_an_update(station: Station) -> None:
    identity = REGISTERED[AppProfileId.WEATHER_REPORT].hex()
    app = station.add(profile="0xBA52", identity=identity)
    station.add(on=False, profile="0xB002", identity="00000000000000bb")
    station.store.set_app_settings(app, "kept")
    station.store.app_keep(app, "QB1BB", b"data", None)
    new = read_app(page(profile="0x0100", identity=identity, release="2.0"))
    with pytest.raises(AppRefused, match="is_an_update"):
        station.apps.add(new)
    with pytest.raises(AppRefused, match="records_waiting"):
        station.apps.add(new, update=True)
    station.store.app_finished(app, None)
    taken = read_app(page(profile="0xB002", identity=identity))
    with pytest.raises(AppRefused, match="number_in_use"):
        station.apps.add(taken, update=True)
    updated = station.apps.add(new, update=True)
    assert (updated.id, updated.on, updated.profile) == (app, True, new.profile)
    assert station.store.app_settings(app) == "kept"
    served = {s.app.profile_id for s in station.runtime.apps}
    assert 0x0100 in served and 0xBA52 not in served
