# SPDX-License-Identifier: AGPL-3.0-or-later
"""Installs Pyrsos on Windows as an operator would and uses it (decision 0162).

    python tools/ci/installer_smoke.py INSTALLER.exe

The installation is silent. Then the icon's program starts the station, which has no file
yet, and its page is there; a second start ends by itself; the installer refuses while it
runs, and the icon beside the clock ends it. The installed Hamlib and modem answer. The demo's
two pages are there. At the end the
program is removed, and what the operator's folder holds stays. Exits non-zero, saying why,
otherwise. Standard library only."""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

PLACE = Path(os.environ.get("LOCALAPPDATA", ""), "Programs", "Pyrsos")
PYTHON = PLACE / "python" / "python.exe"
LOG = Path(os.environ.get("LOCALAPPDATA", ""), "Pyrsos", "station.log")
WM_CLOSE, WM_COMMAND = 0x10, 0x111
NEXT_BUTTON, RETRY_BUTTON = 1, 4
WM_GETTEXT, IF_NOT_HUNG = 0x0D, 2
FIRST_CHILD, NEXT_SIBLING = 5, 2
USER = ctypes.WinDLL("user32")  # type: ignore[attr-defined,unused-ignore]
ICONS = Path(os.environ.get("APPDATA", ""), "Microsoft/Windows/Start Menu/Programs/Pyrsos")
PARTS = """
from pyrsos.gateway.logs import build_info
from pyrsos.gateway.radio.hamlib import Hamlib, program
from pyrsos.gateway.station_setup import modem_missing
assert Hamlib().version() == "4.7.1", Hamlib().version()
assert "Programs" in program("rigctld"), program("rigctld")
assert Hamlib().caps(3088).serial
assert build_info()[1] != "unknown", build_info()
"""
MODEM = "assert modem_missing() is None, modem_missing()\nimport pyrsos.gateway.modem\n"


def check(good: bool, what: str) -> None:
    print(("ok: " if good else "FAILED: ") + what, flush=True)
    if not good:
        raise SystemExit(1)


def page(port: int, within_s: int) -> bool:
    for _ in range(within_s):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as answer:
                return b"<title>Pyrsos" in answer.read()
        except OSError:
            time.sleep(1)
    return False


def start(what: str) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        [str(PYTHON.with_name("pythonw.exe")), "-I", "-m", "pyrsos.start_menu", what]
    )


def within(seconds: int, what: Callable[[], Any]) -> Any:
    for _ in range(seconds * 5):
        if found := what():
            return found
        time.sleep(0.2)
    return None


def exit_chosen() -> bool:
    """As Exit in the menu beside the clock ends the program."""
    window = USER.FindWindowW("Pyrsos", None)
    return bool(window and USER.PostMessageW(window, WM_CLOSE, 0, 0))


def ended(program: subprocess.Popen[bytes]) -> bool:
    if not exit_chosen():
        return False
    try:
        return program.wait(20) == 0
    except subprocess.TimeoutExpired:
        return False


def windows_of(program: subprocess.Popen[bytes]) -> list[int]:
    """The windows of ``program`` that a user could use now. By their process and not by their
    title: that of the installer changes from page to page."""
    found: list[int] = []

    def one(window: int, _: int) -> bool:
        owner = ctypes.c_ulong()
        USER.GetWindowThreadProcessId(window, ctypes.byref(owner))
        usable = USER.IsWindowVisible(window) and USER.IsWindowEnabled(window)
        if owner.value == program.pid and usable:
            found.append(window)
        return True

    kind = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)  # type: ignore[attr-defined,unused-ignore]
    USER.EnumWindows(kind(one), 0)
    return found


def says(window: int) -> str:
    """The title of a window and what stands on it, for the log."""
    found = [window]
    child = USER.GetWindow(window, FIRST_CHILD)
    while child:
        found.append(child)
        child = USER.GetWindow(child, NEXT_SIBLING)
    texts = []
    for part in found:
        text, length = ctypes.create_unicode_buffer(500), ctypes.c_size_t()
        USER.SendMessageTimeoutW(
            part, WM_GETTEXT, len(text), text, IF_NOT_HUNG, 1_000, ctypes.byref(length)
        )
        texts.append(text.value.strip())
    return " | ".join(filter(None, texts)) or "a window without a text"


def by_hand(installer: str) -> bool:
    """Through the installer's pages: Install, then Finish with its box ticked. A question on
    the way gets Retry. The log has what was pressed on, and what was there at the end."""
    program = subprocess.Popen([installer])
    try:
        for _ in range(90):  # 3 minutes
            time.sleep(2)  # a page that has just changed loses what is pressed
            if program.poll() is not None:
                return program.returncode == 0
            for window in windows_of(program):
                for button in (NEXT_BUTTON, RETRY_BUTTON):
                    if USER.IsWindowEnabled(USER.GetDlgItem(window, button)):
                        print("  pressed on:", says(window), flush=True)
                        USER.PostMessageW(window, WM_COMMAND, button, 0)
                        break
        print("  still there:", *map(says, windows_of(program)), sep="\n    ", flush=True)
        return False
    finally:
        program.kill()  # one that is still there would keep this waiting without end
        program.wait()


def main() -> int:
    installer, station_file = sys.argv[1], Path.home() / "pyrsos-station.toml"
    check(not station_file.exists(), "this computer has no station")
    check(subprocess.run([installer, "/S"]).returncode == 0, "installed")
    check(len(list(ICONS.glob("*.lnk"))) == 3, "three icons in the Start menu")
    parts = PARTS + ("" if "--without-modem" in sys.argv else MODEM)
    check(subprocess.run([PYTHON, "-I", "-c", parts]).returncode == 0, "Hamlib and the modem")

    station = start("station")
    try:
        check(page(8080, 60), "the station's page, in setup")
        check(start("station").wait(60) == 0, "a second start opens the page and ends")
        check(subprocess.run([installer, "/S"]).returncode == 2, "not installed over a running one")
        check(ended(station), "ended from beside the clock")
        check("setup mode stopped" in LOG.read_text("utf-8"), "ended in its own order")
    finally:
        station.kill()
        station.wait()
    check(by_hand(installer), "installed again, through its pages")
    check(page(8080, 60), "Finish starts the station")
    check(exit_chosen(), "it has its flame")
    check(within(20, lambda: not USER.FindWindowW("Pyrsos", None)), "and ends")
    time.sleep(3)  # its program, after its window

    demo = start("demo")
    try:
        check(page(8081, 60) and page(8082, 10), "the demo's two pages")
        check(ended(demo), "the demo ended")
    finally:
        demo.kill()
        demo.wait()

    # _?= keeps the uninstaller from going on as a copy of itself, which nobody could wait for.
    gone = subprocess.run(f'"{PLACE / "uninstall.exe"}" /S _?={PLACE}').returncode
    check(gone == 0 and not PYTHON.exists() and not ICONS.exists(), "removed")
    check((Path.home() / "gateway.sqlite3").exists(), "the operator's own files are still there")
    return 0


if __name__ == "__main__":
    sys.exit(main())
