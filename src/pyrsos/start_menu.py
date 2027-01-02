# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the icons of an installed Pyrsos start, on Windows (decision 0162) and Linux (0165), and
what the app on macOS does (0184).

    python -m pyrsos.start_menu station|demo|report|log|again

``station`` runs the gateway with the station file in the user's folder and opens its page in the
browser; without a station file, setup. If the station runs already, it opens the page alone.
``demo`` runs the demo and opens its two pages. There is no window but the browser: while either
runs, Windows has a flame beside the clock, with a menu, and the page can end it. ``report``
packs the station's record and shows where the file is. What the gateway logs, and why it
stopped, is in a file, which ``log`` shows; a failure is also said. ``again`` is the station
after the computer slept: its page is open already."""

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

from pyrsos.gateway import ending, packaged, report
from pyrsos.gateway.__main__ import SETUP_PORT, run
from pyrsos.gateway.config import ConfigError, load_config
from pyrsos.gateway.reach import own_url

if sys.platform == "win32":
    from pyrsos import windows_tray as desk
elif sys.platform == "darwin":
    from pyrsos import mac_desktop as desk
else:
    from pyrsos import linux_desktop as desk

STATION_FILE = "pyrsos-station.toml"
SETUP_PORTS = range(SETUP_PORT, SETUP_PORT + 20)
DEMO_PORT = 8081
ANSWERS_WITHIN_S = 60
ALREADY_EXISTS = 183
LAST_LINES = 8
HOW_IT_ENDS = (
    "It goes on when you close the browser. To end it, right-click the flame beside the clock and"
    " choose Exit."
    if sys.platform == "win32"
    else "It goes on when you close the browser. To end it, right-click the flame in the Dock and"
    " choose Quit."
    if sys.platform == "darwin"
    else "It goes on when you close the browser. To end it, open its page, then Status, End Pyrsos."
)

TEXTS: dict[str, dict[str, str]] = {}
TEXTS["el"] = {
    "Open the page": "Άνοιγμα της σελίδας",
    "Report after a test": "Αναφορά μετά από δοκιμή",
    "Show the log": "Εμφάνιση του αρχείου καταγραφής",
    "Exit": "Έξοδος",
    "Demo, without a radio": "Επίδειξη, χωρίς ασύρματο",
    "Quit Pyrsos": "Τερματισμός του Pyrsos",
    "The station is running": "Ο σταθμός λειτουργεί",
    "The demo is running": "Η επίδειξη λειτουργεί",
    "It goes on when you close the browser. To end it, right-click the flame beside the clock and"
    " choose Exit.": "Συνεχίζει και όταν κλείσετε τον browser. Για να σταματήσει, κάντε δεξί κλικ"
    " στη φλόγα δίπλα στο ρολόι και επιλέξτε Έξοδος.",
    "It goes on when you close the browser. To end it, right-click the flame in the Dock and"
    " choose Quit.": "Συνεχίζει και όταν κλείσετε τον browser. Για να σταματήσει, κάντε δεξί κλικ"
    " στη φλόγα στο Dock και επιλέξτε Τερματισμός.",
    "It goes on when you close the browser. To end it, open its page, then Status, End"
    " Pyrsos.": "Συνεχίζει και όταν κλείσετε τον browser. Για να σταματήσει, ανοίξτε τη σελίδα"
    " του και στην Κατάσταση πατήστε «Τερματισμός του Pyrsos».",
    "Pyrsos has stopped.": "Το Pyrsos σταμάτησε.",
    "The report is ready. Send this file yourself, if you wish. It says which signals the station"
    " sent and heard, with callsigns. No text of a message is in it.": "Η αναφορά είναι έτοιμη."
    " Στείλτε το αρχείο εσείς, αν θέλετε. Λέει ποια σήματα έστειλε και άκουσε ο σταθμός, με"
    " διακριτικά. Δεν περιέχει κείμενο μηνυμάτων.",
}


TEXTS["es"] = {
    "Open the page": "Abrir la página",
    "Report after a test": "Informe tras una prueba",
    "Show the log": "Mostrar el registro",
    "Exit": "Salir",
    "Demo, without a radio": "Demo, sin radio",
    "Quit Pyrsos": "Salir de Pyrsos",
    "The station is running": "La estación está en marcha",
    "The demo is running": "La demo está en marcha",
    "It goes on when you close the browser. To end it, right-click the flame beside the clock and"
    " choose Exit.": "Sigue en marcha cuando cierra el navegador. Para terminar, haga clic con el"
    " botón derecho en la llama junto al reloj y elija Salir.",
    "It goes on when you close the browser. To end it, right-click the flame in the Dock and"
    " choose Quit.": "Sigue en marcha cuando cierra el navegador. Para terminar, haga clic con el"
    " botón derecho en la llama del Dock y elija Salir.",
    "It goes on when you close the browser. To end it, open its page, then Status, End"
    " Pyrsos.": "Sigue en marcha cuando cierra el navegador. Para terminar, abra su página y pulse"
    " Cerrar Pyrsos en Estado.",
    "Pyrsos has stopped.": "Pyrsos se ha detenido.",
    "The report is ready. Send this file yourself, if you wish. It says which signals the station"
    " sent and heard, with callsigns. No text of a message is in it.": "El informe está listo."
    " Envíe usted este archivo, si lo desea. Indica qué señales envió y oyó la estación, con"
    " indicativos. No contiene el texto de ningún mensaje.",
}


def t(text: str) -> str:
    return TEXTS.get(desk.language(), {}).get(text, text)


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
    """Whether no other start of the station is under way; the system ends this with the program."""
    if sys.platform != "win32":
        import fcntl

        own_folder().mkdir(parents=True, exist_ok=True)
        lock = os.open(own_folder() / "station.lock", os.O_CREAT | os.O_RDWR | os.O_CLOEXEC)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(lock)
            return False
        # Never closed from here on: the open file is the lock, for as long as the program runs.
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
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home()), "Pyrsos")
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Pyrsos"
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state", "pyrsos")


@contextlib.contextmanager
def logged(name: str) -> Iterator[Path]:
    """What the program says goes into a file, the one of the start before kept beside it:
    an icon gives it no terminal. What is meant for a terminal alone goes nowhere."""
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


def show(path: Path) -> None:
    """Opens a file, or a folder, as a click on it would."""
    if sys.platform == "win32":
        os.startfile(path)
    else:
        with contextlib.suppress(OSError):
            opens = "open" if sys.platform == "darwin" else "xdg-open"
            subprocess.run([opens, path], check=False, capture_output=True)


def why(log: Path) -> str:
    """The last lines of the log, for a message."""
    lines = log.read_text("utf-8", "replace").strip().splitlines()[-LAST_LINES:]
    return "\n\n".join([t("Pyrsos has stopped."), "\n".join(lines), str(log)])


def with_a_flame(name: str, urls: Sequence[str], work: Callable[[], int]) -> int:
    """``work`` on this thread, which Exit interrupts as Ctrl-C would."""
    ending.page_may_end()
    with logged(name) as log:

        def open_pages() -> None:
            for url in urls:
                webbrowser.open(url)

        def show_log() -> None:
            show(log)

        def make_report() -> None:
            threading.Thread(target=pack_report, args=(Path.home() / STATION_FILE,)).start()

        items = [(t("Open the page"), open_pages), (t("Show the log"), show_log)]
        if name == "station":
            items.insert(1, (t("Report after a test"), make_report))
        place = packaged.folder() or Path()
        end = (t("Exit"), _thread.interrupt_main)
        with desk.Tray(place / "pyrsos.ico", f"Pyrsos, {name}", items, end) as tray:
            tray.notify(
                t(f"The {name} is running"),
                t(HOW_IT_ENDS),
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
            desk.say(why(log), error=True)
        return status


def station(file: Path, open_it: Callable[[str], None] = open_later) -> int:
    url = f"http://127.0.0.1:{SETUP_PORT}/"
    with contextlib.suppress(ConfigError, OSError):  # the gateway says what is wrong with it
        url = own_url(load_config(file).api)
    if not first() or answers(url):
        return 0 if open_page(url) else 1
    port = SETUP_PORT
    if not file.exists():
        port = free_port()
        url = f"http://127.0.0.1:{port}/"
    return with_a_flame("station", [url], lambda: asyncio.run(run(file, port, open_it)))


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
        desk.say(str(e), error=True)
        return 1
    if sys.platform == "win32":
        subprocess.run(f'explorer /select,"{made}"', check=False)
    elif sys.platform == "darwin":
        subprocess.run(["open", "-R", made], check=False)
    else:
        show(made.parent)
    desk.say(
        t(
            "The report is ready. Send this file yourself, if you wish. It says which signals the"
            " station sent and heard, with callsigns. No text of a message is in it."
        )
        + f"\n\n{made}"
    )
    return 0


def show_log(_: Path) -> int:
    show(own_folder() / "station.log")
    return 0


def again(file: Path) -> int:
    return station(file, lambda url: None)


STARTS: dict[str, Callable[[Path], int]] = {
    "station": station,
    "demo": demo,
    "report": pack_report,
    "log": show_log,
    "again": again,
}


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m pyrsos.start_menu")
    p.add_argument("what", choices=STARTS)
    return STARTS[p.parse_args(argv).what](Path.home() / STATION_FILE)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
