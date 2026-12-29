# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the icons of an installed Pyrsos start on Windows (decision 0162).

    pythonw -m pyrsos.start_menu station|demo|report

``station`` runs the gateway with the station file in the user's folder and opens its page in the
browser; without a station file, setup. If the station runs already, it opens the page alone.
``demo`` runs the demo and opens its two pages. While either runs there is a flame beside the
clock, with a menu, and no other window. ``report`` packs the station's record and shows where the
file is. What the gateway logs, and why it stopped, is in a file; a failure is also said."""

from __future__ import annotations

import _thread
import argparse
import asyncio
import contextlib
import ctypes
import io
import os
import socket
import ssl
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

from pyrsos import windows_tray
from pyrsos.gateway import packaged, report
from pyrsos.gateway.__main__ import SETUP_PORT, run
from pyrsos.gateway.config import ConfigError, load_config
from pyrsos.gateway.reach import own_url

STATION_FILE = "pyrsos-station.toml"
SETUP_PORTS = range(SETUP_PORT, SETUP_PORT + 20)
DEMO_PORT = 8081
ANSWERS_WITHIN_S = 60
ALREADY_EXISTS = 183
LAST_LINES = 8

GREEK = {
    "Open the page": "Άνοιγμα της σελίδας",
    "Report after a test": "Αναφορά μετά από δοκιμή",
    "Show the log": "Εμφάνιση του αρχείου καταγραφής",
    "Exit": "Έξοδος",
    "The station is running": "Ο σταθμός λειτουργεί",
    "The demo is running": "Η επίδειξη λειτουργεί",
    "It goes on when you close the browser. To end it, right-click the flame beside the clock and"
    " choose Exit.": "Συνεχίζει και όταν κλείσετε τον browser. Για να σταματήσει, κάντε δεξί κλικ"
    " στη φλόγα δίπλα στο ρολόι και επιλέξτε Έξοδος.",
    "Pyrsos has stopped.": "Το Pyrsos σταμάτησε.",
    "The report is ready. Send this file yourself, if you wish. It says which signals the station"
    " sent and heard, with callsigns. No text of a message is in it.": "Η αναφορά είναι έτοιμη."
    " Στείλτε το αρχείο εσείς, αν θέλετε. Λέει ποια σήματα έστειλε και άκουσε ο σταθμός, με"
    " διακριτικά. Δεν περιέχει κείμενο μηνυμάτων.",
}


def t(text: str) -> str:
    return GREEK[text] if windows_tray.in_greek() else text


def answers(url: str) -> bool:
    """Whether a page of Pyrsos is there. Its certificate, if it has one, is the operator's own."""
    trust = ssl.create_default_context()
    trust.check_hostname, trust.verify_mode = False, ssl.CERT_NONE
    ask = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=trust)
    )
    try:
        with ask.open(url, timeout=2) as page:
            return b"<title>Pyrsos" in page.read(4_096)
    except (OSError, ValueError):
        return False


def open_page(url: str) -> bool:
    """Opens the page as soon as it is there."""
    for _ in range(ANSWERS_WITHIN_S * 2):
        if answers(url):
            return webbrowser.open(url)
        time.sleep(0.5)
    return False


def open_later(url: str) -> None:
    threading.Thread(target=open_page, args=(url,), name="page", daemon=True).start()


def first() -> bool:
    """Whether no other start of the station is under way; Windows ends this with the program."""
    if sys.platform != "win32":
        return True
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p  # kept open for as long as the program runs
    kernel.CreateMutexW(None, 0, "Local\\pyrsos-station")
    return bool(ctypes.get_last_error() != ALREADY_EXISTS)


def free_port(ports: Sequence[int] = SETUP_PORTS) -> int:
    """For a new station; the first, whose failure the gateway explains, if none is free."""
    for port in ports:
        with socket.socket() as s, contextlib.suppress(OSError):
            if sys.platform == "win32":  # where a port in use could be taken
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            s.bind(("127.0.0.1", port))
            return port
    return ports[0]


def own_folder() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", Path.home()), "Pyrsos")


@contextlib.contextmanager
def logged(name: str) -> Iterator[Path]:
    """What the program says goes into a file, the one of the start before kept beside it:
    ``pythonw`` has no terminal. What is meant for a terminal alone goes nowhere."""
    path = own_folder() / f"{name}.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):  # there is none yet
        path.replace(path.with_suffix(".old.log"))
    with path.open("ab", buffering=0) as file, open(os.devnull, "w") as nowhere:
        sys.stdout = nowhere
        os.dup2(file.fileno(), 2)  # the gateway's log writes to it, decision 0157
        sys.stderr = io.TextIOWrapper(
            os.fdopen(2, "ab", buffering=0, closefd=False), "utf-8", write_through=True
        )
        yield path


def why(log: Path) -> str:
    """The last lines of the log, for a message."""
    lines = log.read_text("utf-8", "replace").strip().splitlines()[-LAST_LINES:]
    return "\n\n".join([t("Pyrsos has stopped."), "\n".join(lines), str(log)])


def with_a_flame(name: str, urls: Sequence[str], work: Callable[[], int]) -> int:
    """``work`` on this thread, which Exit interrupts as Ctrl-C would."""
    with logged(name) as log:

        def open_pages() -> None:
            for url in urls:
                webbrowser.open(url)

        def show_log() -> None:
            os.startfile(log)  # type: ignore[attr-defined,unused-ignore]

        def make_report() -> None:
            threading.Thread(target=pack_report, args=(Path.home() / STATION_FILE,)).start()

        items = [(t("Open the page"), open_pages), (t("Show the log"), show_log)]
        if name == "station":
            items.insert(1, (t("Report after a test"), make_report))
        place = packaged.folder() or Path()
        end = (t("Exit"), _thread.interrupt_main)
        with windows_tray.Tray(place / "pyrsos.ico", f"Pyrsos, {name}", items, end) as tray:
            tray.notify(
                t(f"The {name} is running"),
                t(
                    "It goes on when you close the browser. To end it, right-click the flame"
                    " beside the clock and choose Exit."
                ),
            )
            try:
                status = work()
            except KeyboardInterrupt:
                status = 0
            except SystemExit as e:  # the web server's way to say that it cannot listen
                status = e.code if isinstance(e.code, int) else 1
            except Exception:
                traceback.print_exc()
                status = 1
        if status:
            windows_tray.say(why(log), error=True)
        return status


def station(file: Path) -> int:
    url = f"http://127.0.0.1:{SETUP_PORT}/"
    with contextlib.suppress(ConfigError, OSError):  # the gateway says what is wrong with it
        url = own_url(load_config(file).api)
    if not first() or answers(url):
        return 0 if open_page(url) else 1
    port = SETUP_PORT
    if not file.exists():
        port = free_port()
        url = f"http://127.0.0.1:{port}/"
    return with_a_flame("station", [url], lambda: asyncio.run(run(file, port, open_later)))


def demo(_: Path) -> int:
    from pyrsos.demo.__main__ import main

    urls = [f"http://127.0.0.1:{port}/" for port in (DEMO_PORT, DEMO_PORT + 1)]
    if all(map(answers, urls)):
        return 0 if all(map(webbrowser.open, urls)) else 1

    def work() -> int:
        for url in urls:
            open_later(url)
        asyncio.run(main(["--data", str(own_folder() / "demo"), "--port", str(DEMO_PORT)]))
        return 0

    return with_a_flame("demo", urls, work)


def pack_report(file: Path) -> int:
    try:
        made = report.write(load_config(file), file.parent)
    except (ConfigError, OSError) as e:
        windows_tray.say(str(e), error=True)
        return 1
    subprocess.run(f'explorer /select,"{made}"', check=False)
    windows_tray.say(
        t(
            "The report is ready. Send this file yourself, if you wish. It says which signals the"
            " station sent and heard, with callsigns. No text of a message is in it."
        )
        + f"\n\n{made}"
    )
    return 0


STARTS: dict[str, Callable[[Path], int]] = {
    "station": station,
    "demo": demo,
    "report": pack_report,
}


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="pythonw -m pyrsos.start_menu")
    p.add_argument("what", choices=STARTS)
    return STARTS[p.parse_args(argv).what](Path.home() / STATION_FILE)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
