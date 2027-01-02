# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the app on macOS starts says there, and that it ends with the app (decision 0184)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from pyrsos import mac_desktop

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="for macOS, runs on Linux too")
STATION = """
import _thread, sys, time
from pathlib import Path
from pyrsos.mac_desktop import Tray
with Tray(Path(), "", [], ("", _thread.interrupt_main)):
    print("runs", flush=True)
    try:
        time.sleep(30)
    except KeyboardInterrupt:
        print("ended", flush=True)
"""


def test_the_language_is_the_one_the_app_found(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYRSOS_LANGUAGE", raising=False)
    assert mac_desktop.language() == ""
    monkeypatch.setenv("PYRSOS_LANGUAGE", "el")
    assert mac_desktop.language() == "el"


def test_texts_are_given_to_the_script_and_are_no_part_of_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ran: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", lambda command, **_: ran.append(command))
    with mac_desktop.Tray(Path("icon"), "Pyrsos", [], ("Exit", lambda: None)) as tray:
        tray.notify("The station is running", 'a " quote')
    mac_desktop.say("why", error=True)
    assert ran[0][1:] == ["-e", mac_desktop.NOTIFY, "The station is running", 'a " quote']
    assert ran[1][1:] == ["-e", mac_desktop.SAY, "why", "error"]

    def missing(*_: object, **__: object) -> None:
        raise FileNotFoundError

    monkeypatch.setattr(subprocess, "run", missing)
    mac_desktop.say("why")


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS' own")
@pytest.mark.parametrize("script", [mac_desktop.NOTIFY, mac_desktop.SAY])
def test_macos_understands_the_scripts(script: str, tmp_path: Path) -> None:
    command = ["/usr/bin/osacompile", "-o", tmp_path / "s.scpt", "-e", script]
    subprocess.run(command, check=True)


def test_it_ends_when_the_app_is_gone_and_not_without_one() -> None:
    command = [sys.executable, "-c", STATION]
    env = {**os.environ, "PYTHONPATH": str(Path(mac_desktop.__file__).parents[1])}
    with subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env
    ) as station:
        assert station.stdin is not None and station.stdout is not None
        assert station.stdout.readline() == "runs\n"
        with pytest.raises(subprocess.TimeoutExpired):
            station.wait(0.5)
        station.stdin.close()
        assert station.stdout.readline() == "ended\n"
