# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Windows installer, the packages for Debian and the app for macOS: their names, and what
goes in as it is (decisions 0162, 0166, 0184)."""

import configparser
import os
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from pyrsos import start_menu
from tools.installer import build, deb, mac

LINUX_ONLY = pytest.mark.skipif(sys.platform != "linux", reason="for a Linux shell")


def test_the_version_is_in_the_name_and_between_releases_the_commit() -> None:
    name = build.file_name
    assert name("0.4.0", "0123456789ab", "v0.4.0") == "Pyrsos-Setup-0.4.0.exe"
    assert name("0.4.0", "0123456789ab", None) == "Pyrsos-Setup-0.4.0-0123456789ab.exe"
    changed = name("0.4.0", "0123456789ab with changes", None)
    assert changed == "Pyrsos-Setup-0.4.0-0123456789ab-with-changes.exe"
    assert name("0.4.0", "0123456789ab", None, "Pyrsos", ".dmg") == "Pyrsos-0.4.0-0123456789ab.dmg"


def test_the_tag_of_a_release_names_its_version() -> None:
    version = build.version_of(None)
    assert build.version_of(f"v{version}") == version
    with pytest.raises(SystemExit, match=f"does not name version {version}"):
        build.version_of("v99.0.0")


@pytest.mark.skipif(shutil.which("dpkg") is None, reason="needs dpkg")
def test_a_package_between_releases_is_newer_than_the_release_before_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(deb, "run", lambda *_, **__: "20261230120000\n")
    monkeypatch.setattr(deb, "commit", lambda: "0123456789ab with changes")
    between = deb.debian_version("0.3.0", None)
    assert between == "0.3.0+20261230120000.0123456789ab.with.changes"
    assert deb.debian_version("0.4.0", "v0.4.0") == "0.4.0"
    for older, newer in (("0.3.0", between), (between, "0.4.0")):
        assert subprocess.run(["dpkg", "--compare-versions", older, "lt", newer]).returncode == 0


def test_each_icon_starts_what_there_is() -> None:
    started = set()
    for path in deb.LINUX.glob("*.desktop"):
        entry = configparser.ConfigParser(interpolation=None)
        entry.read(path, "utf-8")
        program, *options, what = entry["Desktop Entry"]["Exec"].split()
        assert program == "/opt/pyrsos/python/bin/python3"
        assert options == ["-I", "-m", "pyrsos.start_menu"]
        started.add(what)
    assert started == {"station", "demo", "report"} <= set(start_menu.STARTS)
    assert {p.name for p in deb.LINUX.iterdir()} == {*deb.PLACES, "control"}


def test_the_app_for_macos_starts_what_there_is_in_each_language() -> None:
    source = (mac.MAC / "app.c").read_text("utf-8")
    started = set(re.findall(r'start\("(\w+)"', source))
    assert started == set(start_menu.STARTS)
    menu = re.findall(r'add\(menu, "([^"]+)"', source)
    assert len(menu) == 5
    for texts in start_menu.TEXTS.values():
        assert set(menu) <= texts.keys()
        assert plistlib.loads(mac.strings(texts)) == texts
    assert mac.MICROPHONE_IN.keys() == start_menu.TEXTS.keys()


def test_what_macos_reads_about_the_app() -> None:
    info = plistlib.loads(plistlib.dumps(mac.info("0.7.0")))
    assert info["CFBundleShortVersionString"] == info["CFBundleVersion"] == "0.7.0"
    assert info["CFBundleLocalizations"] == ["en", "el", "es"]
    assert (mac.MAC / f"{info['CFBundleIconFile']}.icns").read_bytes()[:4] == b"icns"
    assert info["NSMicrophoneUsageDescription"]  # without it macOS ends whoever listens


@LINUX_ONLY
def test_the_command_starts_what_it_names(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYRSOS_STATION", raising=False)
    says = tmp_path / "python3"
    says.write_text('#!/bin/sh\necho "$@"\n')
    says.chmod(0o755)
    command = tmp_path / "pyrsos"
    text = (deb.LINUX / "pyrsos").read_text("utf-8")
    command.write_text(text.replace("/opt/pyrsos/python/bin/python3", str(says)))

    def said(*words: str, **more: str) -> tuple[int, str]:
        env = {**os.environ, "HOME": "/home/op", **more}
        done = subprocess.run(["sh", command, *words], capture_output=True, text=True, env=env)
        return done.returncode, done.stdout.strip()

    file = "/home/op/pyrsos-station.toml"
    assert said() == (0, f"-I -m pyrsos.gateway {file}")
    assert said("station", PYRSOS_STATION="/x y.toml") == (0, "-I -m pyrsos.gateway /x y.toml")
    assert said("demo", "--fresh") == (0, "-I -m pyrsos.demo --fresh")
    for word, module in (
        ("setup", "setup"),
        ("levels", "set_levels"),
        ("ptt-test", "ptt_test"),
        ("report", "report"),
        ("tokens", "tokens"),
    ):
        assert said(word) == (0, f"-I -m pyrsos.gateway.{module} {file}")
        assert (Path(start_menu.__file__).parent / "gateway" / f"{module}.py").is_file()
        assert f"\npyrsos {word} " in said("help")[1]
    assert said("help")[0] == 0 and said("nonsense")[0] == 2
