# SPDX-License-Identifier: AGPL-3.0-or-later
"""Installs Pyrsos.app as an operator would and uses it (decision 0184).

    python3 tools/ci/mac_smoke.py Pyrsos-VERSION.dmg

The app is copied out of the disk image. Its Hamlib, modem and sound answer. Then macOS starts
it, as a click does: the station has no file yet, and its page is there; a second click starts
no second one; Quit ends the station in its own order, and so does its page. A killed app
leaves no station behind. The demo has its two pages. Using it changes nothing in the app, whose
signature would not hold then. Exits non-zero, saying why, otherwise. Standard library only."""

from __future__ import annotations

import ctypes
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

APP = Path("/Applications/Pyrsos.app")
PLACE = APP / "Contents/Resources"
PYTHON = PLACE / "python/bin/python3"
LOG = Path.home() / "Library/Application Support/Pyrsos/station.log"
IDENTIFIER = b"me.sv1teu.pyrsos"
PARTS = """
from pyrsos.gateway.logs import build_info
from pyrsos.gateway.radio.hamlib import Hamlib, program
from pyrsos.gateway.station_setup import modem_missing
from pyrsos.gateway.sound import coreaudio
assert Hamlib().version() == "4.7.1", Hamlib().version()
assert "Pyrsos.app" in program("rigctld"), program("rigctld")
assert Hamlib().caps(3088).serial
assert modem_missing() is None, modem_missing()
import pyrsos.gateway.modem
coreaudio.library(coreaudio.library_path())
coreaudio.system().devices()
assert build_info()[1] != "unknown", build_info()
"""


def check(good: object, what: str) -> None:
    print(("ok: " if good else "FAILED: ") + what, flush=True)
    if not good:
        raise SystemExit(1)


def within(seconds: int, what: Callable[[], object]) -> bool:
    for _ in range(seconds * 5):
        if what():
            return True
        time.sleep(0.2)
    return False


def page(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as answer:
            return b"<title>Pyrsos" in answer.read()
    except OSError:
        return False


def post(path: str, token: str = "") -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    ask = urllib.request.Request(f"http://127.0.0.1:8080{path}", b"", headers)
    with urllib.request.urlopen(ask, timeout=10) as answer:
        said: dict[str, str] = json.load(answer)
        return said


def send(to: int | None, method: str, *given: int | None) -> int | None:
    """A message of Objective-C, whose answer is an object or a number."""
    objc, pointer = ctypes.CDLL("/usr/lib/libobjc.A.dylib"), ctypes.c_void_p
    objc.sel_registerName.restype = pointer
    kind = ctypes.CFUNCTYPE(pointer, pointer, pointer, *(pointer for _ in given))
    answer: int | None = kind(("objc_msgSend", objc))(
        to, objc.sel_registerName(method.encode()), *given
    )
    return answer


def class_named(name: bytes) -> int | None:
    objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
    objc.objc_getClass.restype = ctypes.c_void_p
    found: int | None = objc.objc_getClass(name)
    return found


def running() -> list[int]:
    """The processes of the app, as macOS knows it; none when it has ended."""
    found = subprocess.run(
        ["pgrep", "-f", f"^{APP}/Contents/MacOS/Pyrsos"], capture_output=True, text=True
    )
    return [int(pid) for pid in found.stdout.split()]


def quit_chosen() -> bool:
    """As Quit in the Dock asks the app to end."""
    ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
    send(send(class_named(b"NSAutoreleasePool"), "alloc"), "init")
    text = ctypes.cast(ctypes.c_char_p(IDENTIFIER), ctypes.c_void_p).value
    name = send(class_named(b"NSString"), "stringWithUTF8String:", text)
    applications = send(
        class_named(b"NSRunningApplication"), "runningApplicationsWithBundleIdentifier:", name
    )
    application = send(applications, "firstObject")
    return application is not None and bool((send(application, "terminate") or 0) & 0xFF)


def click() -> bool:
    return subprocess.run(["open", APP]).returncode == 0


def install(image: str) -> None:
    with tempfile.TemporaryDirectory() as folder:
        attach = ("hdiutil", "attach", "-quiet", "-readonly", "-nobrowse", "-mountpoint", folder)
        subprocess.run([*attach, image], check=True)
        try:
            check((Path(folder) / "Applications").is_symlink(), "the folder to drag it to")
            subprocess.run(["ditto", f"{folder}/Pyrsos.app", APP], check=True)
        finally:
            subprocess.run(["hdiutil", "detach", "-quiet", "-force", folder], check=True)


def sealed() -> bool:
    command = ["codesign", "--verify", "--deep", "--strict", "--verbose=2", str(APP)]
    return subprocess.run(command).returncode == 0


def use() -> None:
    check(subprocess.run([PYTHON, "-I", "-B", "-c", PARTS]).returncode == 0, "its parts answer")
    check(click() and within(90, lambda: page(8080)), "a click starts the station, in setup")
    (app,) = running()
    check(click(), "a second click")
    time.sleep(5)
    check(running() == [app] and page(8080), "starts no second one")
    check(quit_chosen() and within(30, lambda: not running()), "Quit ends the app")
    check(not page(8080) and "setup mode stopped" in LOG.read_text("utf-8"), "in its own order")

    check(click() and within(90, lambda: page(8080)), "started again")
    post("/api/v1/setup/end", post("/api/v1/local")["token"])
    check(within(30, lambda: not running()), "the page, signed in without a token, ends it")

    check(click() and within(90, lambda: page(8080)), "started again")
    os.kill(running()[0], signal.SIGKILL)
    check(within(30, lambda: not page(8080)), "a killed app leaves no station behind")

    demo = subprocess.Popen(
        [PYTHON, "-I", "-B", "-m", "pyrsos.start_menu", "demo"], stdin=subprocess.PIPE
    )
    try:
        check(within(90, lambda: page(8081) and page(8082)), "the demo's two pages")
        demo.send_signal(signal.SIGINT)
        check(demo.wait(60) == 0, "the demo ended")
    finally:
        demo.kill()
        demo.wait()
    check(sealed(), "using it has changed nothing in it")


def main() -> int:
    check(not (Path.home() / "pyrsos-station.toml").exists(), "this computer has no station")
    check(not APP.exists(), "and no Pyrsos")
    install(sys.argv[1])
    check(sealed(), "its signature holds")
    try:
        use()
    except BaseException:
        if LOG.is_file():
            print(LOG.read_text("utf-8", "replace")[-4000:])
        raise
    finally:
        for pid in running():
            os.kill(pid, signal.SIGKILL)
    shutil.rmtree(APP)
    check((Path.home() / "gateway.sqlite3").exists(), "the operator's own files are still there")
    return 0


if __name__ == "__main__":
    sys.exit(main())
