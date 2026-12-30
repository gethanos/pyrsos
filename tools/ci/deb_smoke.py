# SPDX-License-Identifier: AGPL-3.0-or-later
"""Installs the package of Pyrsos as an operator would and uses it (decision 0166).

    python3 tools/ci/deb_smoke.py PACKAGE.deb

apt installs it with Hamlib. Then the icon's command starts the station, which has no file yet,
and its page is there; a second start ends by itself; the package refuses to be installed again
while it runs, and the page ends it. The installed modem answers. The same for the demo's two
pages. At the end the package is removed, and what the operator's folder holds stays. Exits
non-zero, saying why, otherwise. It uses sudo, and the standard library only."""

from __future__ import annotations

import configparser
import json
import os
import shlex
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

PLACE = Path("/opt/pyrsos")
PYTHON = PLACE / "python/bin/python3"
ICONS = Path("/usr/share/applications")
LOG = Path.home() / ".local/state/pyrsos/station.log"
MODEM = """
from pyrsos.gateway.logs import build_info
from pyrsos.gateway.radio.hamlib import Hamlib
from pyrsos.gateway.station_setup import modem_missing
assert modem_missing() is None, modem_missing()
import pyrsos.gateway.modem
assert Hamlib().version(), "no Hamlib"
assert build_info()[1] != "unknown", build_info()
"""


def check(good: bool, what: str) -> None:
    print(("ok: " if good else "FAILED: ") + what, flush=True)
    if not good:
        raise SystemExit(1)


def apt(*command: str) -> int:
    sudo = [] if os.getuid() == 0 else ["sudo"]
    env = {**os.environ, "DEBIAN_FRONTEND": "noninteractive"}
    return subprocess.run([*sudo, "apt-get", *command], env=env, check=False).returncode


def page(port: int, within_s: int = 60) -> bool:
    for _ in range(within_s):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as answer:
                return b"<title>Pyrsos" in answer.read()
        except OSError:
            time.sleep(1)
    return False


def post(port: int, path: str, token: str = "") -> dict[str, str]:
    url = f"http://127.0.0.1:{port}{path}"
    ask = urllib.request.Request(url, b"", {"Authorization": f"Bearer {token}"} if token else {})
    with urllib.request.urlopen(ask, timeout=10) as answer:
        said: dict[str, str] = json.load(answer)
        return said


started: list[subprocess.Popen[bytes]] = []


def icon(name: str) -> subprocess.Popen[bytes]:
    """What a click on it runs, with a browser that shows nothing."""
    entry = configparser.ConfigParser(interpolation=None)
    entry.optionxform = str  # type: ignore[assignment,method-assign]
    entry.read(ICONS / f"{name}.desktop", "utf-8")
    command = shlex.split(entry["Desktop Entry"]["Exec"])
    started.append(subprocess.Popen(command, env={**os.environ, "BROWSER": "true"}))
    return started[-1]


def main() -> int:
    package = Path(sys.argv[1]).resolve()
    check(apt("install", "-y", str(package)) == 0 and PYTHON.is_file(), "installed by apt")
    check(subprocess.run([PYTHON, "-I", "-c", MODEM]).returncode == 0, "its modem and Hamlib")
    check(subprocess.run(["pyrsos", "help"]).returncode == 0, "the command")
    station = icon("pyrsos")
    try:
        check(page(8080), "the icon starts the station, and setup is there")
        check(icon("pyrsos").wait(30) == 0, "a second start opens the page alone")
        check(apt("install", "-y", "--reinstall", str(package)) != 0, "refused while it runs")
        check(station.poll() is None and page(8080, 5), "the station still runs")
        post(8080, "/api/v1/setup/end", post(8080, "/api/v1/local")["token"])
        check(station.wait(30) == 0, "the page ends it")
        check(LOG.is_file(), "its log")
        check(apt("install", "-y", "--reinstall", str(package)) == 0, "then installed again")
        demo = icon("pyrsos-demo")
        check(page(8081) and page(8082), "the demo's two pages")
        post(8081, "/api/v1/end", post(8081, "/api/v1/local")["token"])
        check(demo.wait(60) == 0, "its page ends it")
    except BaseException:
        if LOG.is_file():
            print(LOG.read_text("utf-8", "replace")[-4000:])
        raise
    finally:
        for program in started:
            program.terminate()
    check(apt("remove", "-y", "pyrsos") == 0, "removed")
    check(not PLACE.exists() and LOG.is_file(), "nothing of it is left but the user's own files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
