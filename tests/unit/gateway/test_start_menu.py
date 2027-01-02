# SPDX-License-Identifier: AGPL-3.0-or-later
"""The icons of an installed Pyrsos, and what differs in one (decision 0162)."""

import ctypes
import http.server
import os
import socket
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from pyrsos import start_menu
from pyrsos.gateway import ending, packaged
from pyrsos.gateway.config import ApiConfig
from pyrsos.gateway.logs import build_info
from pyrsos.gateway.newer import UPDATE_LINE, Newer
from pyrsos.gateway.radio import hamlib
from pyrsos.gateway.reach import own_url, token_command
from pyrsos.gateway.store import Store
from tests.unit.gateway.test_config import FULL


@pytest.fixture
def page() -> Iterator[http.server.HTTPServer]:
    """A web server on a port of its own: what is at /, or 404."""

    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(200)
            self.end_headers()
            self.wfile.write(self.server.page)  # type: ignore[attr-defined]

        def log_message(self, *_: Any) -> None: ...

    server = http.server.HTTPServer(("127.0.0.1", 0), Page)
    server.page = b"<title>Pyrsos-IM</title>"  # type: ignore[attr-defined]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    urls: list[str] = []
    monkeypatch.setattr(start_menu.webbrowser, "open", lambda url: urls.append(url) or True)
    monkeypatch.setattr(start_menu, "time", SimpleNamespace(sleep=lambda s: None))
    return urls


class Flame:
    """In the place of the icon beside the clock, and of Windows' messages."""

    def __init__(self) -> None:
        self.items: list[Any] = []
        self.end: Any = None
        self.said: list[tuple[str, bool]] = []
        self.notified = self.done = False

    def __call__(self, icon: Path, tip: str, items: list[Any], end: Any) -> "Flame":
        self.items, self.end = items, end
        return self

    def __enter__(self) -> "Flame":
        return self

    def __exit__(self, *_: object) -> None:
        self.done = True

    def notify(self, title: str, text: str) -> None:
        self.notified = True


@pytest.fixture
def flame(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Flame]:
    it = Flame()
    monkeypatch.setattr(start_menu.desk, "Tray", it)
    monkeypatch.setattr(start_menu.desk, "language", lambda: "en")
    monkeypatch.setattr(
        start_menu.desk, "say", lambda text, error=False: it.said.append((text, error))
    )
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(ending, "_from_the_page", False)
    monkeypatch.setattr(start_menu.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(sys, "stdout", sys.stdout)
    monkeypatch.setattr(sys, "stderr", sys.stderr)
    kept = os.dup(2)  # what a start sends to its log
    yield it
    os.dup2(kept, 2)
    os.close(kept)


def station_file(folder: Path, port: int) -> Path:
    file = folder / start_menu.STATION_FILE
    file.write_text(FULL.replace("port = 8080", f"port = {port}"), encoding="utf-8")
    return file


def test_a_station_that_runs_already_only_has_its_page_opened(
    page: Any, opened: list[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def run(*_: Any) -> int:
        raise AssertionError("a second gateway")

    monkeypatch.setattr(start_menu, "run", run)
    monkeypatch.setattr(start_menu, "first", lambda: True)
    monkeypatch.setattr(start_menu, "SETUP_PORT", page.server_port)  # it is in setup
    assert start_menu.station(tmp_path / start_menu.STATION_FILE) == 0
    assert opened == [f"http://127.0.0.1:{page.server_port}/"]


def test_a_second_start_waits_for_the_first(
    opened: list[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    looks = iter([False, False, True])
    monkeypatch.setattr(start_menu, "first", lambda: False)
    monkeypatch.setattr(start_menu, "answers", lambda url: next(looks))
    assert start_menu.station(tmp_path / start_menu.STATION_FILE) == 0 and len(opened) == 1


def test_another_page_on_the_port_is_not_the_station(page: Any, opened: list[str]) -> None:
    page.page = b"<title>A router</title>"
    url = f"http://127.0.0.1:{page.server_port}/"
    assert not start_menu.answers(url) and not start_menu.open_page(url) and not opened


def test_a_new_station_gets_a_port_that_is_free() -> None:
    with socket.socket() as other, socket.socket() as spare:
        other.bind(("127.0.0.1", 0))
        spare.bind(("127.0.0.1", 0))
        taken, free = other.getsockname()[1], spare.getsockname()[1]
        spare.close()
        assert start_menu.free_port([taken, free]) == free
        assert start_menu.free_port([taken]) == taken


@pytest.mark.parametrize(
    ("ending", "status", "said"),
    [
        (0, 0, None),
        (KeyboardInterrupt(), 0, None),  # Exit, before the gateway takes it as its end
        (1, 1, "the port is in use"),
        (SystemExit(3), 3, "the port is in use"),
        (RuntimeError("no radio"), 1, "RuntimeError: no radio"),
    ],
)
def test_a_failure_is_said_with_the_last_lines_of_the_log(
    ending: Any, status: int, said: str | None, flame: Flame
) -> None:
    def work() -> int:
        print("for a terminal alone")
        os.write(2, b"the port is in use\n")
        if isinstance(ending, BaseException):
            raise ending
        return int(ending)

    assert start_menu.with_a_flame("station", ["http://x/"], work) == status
    assert flame.notified and flame.done
    if said is None:
        assert not flame.said
    else:
        ((text, error),) = flame.said
        assert said in text and error and "for a terminal" not in text


def test_the_log_of_the_start_before_is_kept(flame: Flame) -> None:
    terminal = os.dup(2)
    for n in (1, 2):
        start_menu.with_a_flame("station", [], lambda n=n: os.write(2, b"run %d\n" % n) * 0)
        os.dup2(terminal, 2)  # each start is a program of its own
    os.close(terminal)
    folder = start_menu.own_folder()
    assert (folder / "station.log").read_text() == "run 2\n"
    assert (folder / "station.old.log").read_text() == "run 1\n"


def test_the_menu_beside_the_clock(flame: Flame, opened: list[str]) -> None:
    start_menu.with_a_flame("station", ["http://x/"], lambda: 0)
    assert [text for text, _ in flame.items] == [
        "Open the page",
        "Report after a test",
        "Show the log",
    ]
    flame.items[0][1]()
    assert opened == ["http://x/"]

    def exits() -> int:
        flame.end[1]()
        time.sleep(5)  # Exit interrupts it, as Ctrl-C would
        return 1

    assert start_menu.with_a_flame("demo", ["http://x/"], exits) == 0
    assert [text for text, _ in flame.items] == ["Open the page", "Show the log"]


def test_a_station_starts_and_opens_its_page(
    flame: Flame, opened: list[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    started: list[tuple[Any, ...]] = []

    async def run(*given: Any) -> int:
        started.append(given)
        return 0

    monkeypatch.setattr(start_menu, "run", run)
    monkeypatch.setattr(start_menu, "first", lambda: True)
    monkeypatch.setattr(start_menu, "answers", lambda url: False)
    file = tmp_path / start_menu.STATION_FILE
    assert start_menu.station(file) == 0
    ((given, port, opens),) = started
    assert given == file and port in start_menu.SETUP_PORTS and opens is start_menu.open_later
    flame.items[0][1]()
    assert opened == [f"http://127.0.0.1:{port}/"]


def test_after_a_sleep_the_page_is_not_opened_again(
    flame: Flame, opened: list[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def run(file: Path, port: int, open_it: Any) -> int:
        open_it("http://x/")
        return 0

    monkeypatch.setattr(start_menu, "run", run)
    monkeypatch.setattr(start_menu, "first", lambda: True)
    monkeypatch.setattr(start_menu, "answers", lambda url: False)
    monkeypatch.setattr(start_menu.Path, "home", lambda: tmp_path)
    assert start_menu.main(["again"]) == 0 and not opened


def test_the_log_is_shown(flame: Flame, monkeypatch: pytest.MonkeyPatch) -> None:
    shown: list[Path] = []
    monkeypatch.setattr(start_menu, "show", shown.append)
    assert start_menu.main(["log"]) == 0
    assert shown == [start_menu.own_folder() / "station.log"]


def test_the_report_is_made_beside_the_station_file(
    flame: Flame, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    shown: list[Any] = []
    explorer = SimpleNamespace(run=lambda command, **_: shown.append(command))
    monkeypatch.setattr(start_menu, "subprocess", explorer)
    monkeypatch.setattr(start_menu.report.Hamlib, "version", lambda self: "4.7.1")
    assert start_menu.main(["report"]) == 1  # no station yet
    assert flame.said.pop()[1]
    station_file(tmp_path, 8080)
    assert start_menu.main(["report"]) == 0
    (made,) = tmp_path.glob("pyrsos-report-*.zip")
    places = {"win32": f'explorer /select,"{made}"', "darwin": ["open", "-R", made]}
    assert shown == [places.get(sys.platform, ["xdg-open", tmp_path])]
    ((text, error),) = flame.said
    assert str(made) in text and not error


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' own")
@pytest.mark.parametrize("how", ["close", "end of the session"])
def test_windows_ends_the_program_from_beside_the_clock(how: str) -> None:
    from pyrsos import windows_tray as tray

    ended, returned = threading.Event(), threading.Event()
    user = ctypes.WinDLL("user32")
    with tray.Tray(Path("no-such.ico"), "a test", [], ("Exit", ended.set)) as t:
        window = t._window
        assert user.IsWindow(window)
        assert user.SendMessageW(window, tray.WM_QUERYENDSESSION, 0, 0) == 1 and not ended.is_set()

        def tell() -> None:
            if how == "close":
                user.SendMessageW(window, tray.WM_CLOSE, 0, 0)
            else:
                user.SendMessageW(window, tray.WM_ENDSESSION, 1, 0)
            returned.set()

        threading.Thread(target=tell, daemon=True).start()
        assert ended.wait(5)
        # Windows ends the program when the message returns: not before its work is done.
        assert returned.wait(0.5) is (how == "close")
        t.done.set()
        assert returned.wait(5)
    assert not user.IsWindow(window)


@pytest.mark.parametrize("language", ["el", "es"])
def test_every_text_is_there_in(language: str, monkeypatch: pytest.MonkeyPatch) -> None:
    assert start_menu.TEXTS["el"].keys() == start_menu.TEXTS["es"].keys()
    source = Path(start_menu.__file__).read_text(encoding="utf-8")
    monkeypatch.setattr(start_menu.desk, "language", lambda: language)
    for text in (
        start_menu.HOW_IT_ENDS,
        "Open the page",
        "The station is running",
        "The demo is running",
        "Exit",
    ):
        assert start_menu.t(text) != text
    assert source.count(" t(") + source.count("(t(") >= 8


def test_the_system_knows_the_first_start_from_the_second(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert start_menu.first() and not start_menu.first()


@pytest.mark.skipif(sys.platform != "linux", reason="counts the open files in /proc")
def test_a_second_start_leaves_no_file_open(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert start_menu.first()
    before = len(os.listdir("/proc/self/fd"))
    assert not start_menu.first() and len(os.listdir("/proc/self/fd")) == before


COMMAND = '& "%s" -m' if sys.platform == "win32" else "%s -m"


@pytest.fixture
def installed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    place = tmp_path / "Programs" / "Pyrsos"
    (place / "python").mkdir(parents=True)
    (place / packaged.COMMIT_FILE).write_text("0123456789ab\n", "ascii")
    monkeypatch.setattr(packaged.sys, "prefix", str(place / "python"))
    monkeypatch.setattr(packaged.sys, "executable", str(place / "python" / "python.exe"))
    monkeypatch.delenv("PYRSOS_COMMIT", raising=False)
    return place


def test_an_installation_knows_its_commit_its_hamlib_and_its_commands(
    installed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert build_info()[1] == "0123456789ab"
    assert token_command("s.toml").startswith(COMMAND % (installed / "python" / "python.exe"))
    program = installed / "hamlib" / "bin" / "rigctld.exe"
    program.parent.mkdir(parents=True)
    program.write_bytes(b"")
    monkeypatch.setattr(hamlib.sys, "platform", "win32")
    assert hamlib.program("rigctld") == str(program)
    monkeypatch.setattr(hamlib.sys, "platform", "darwin")
    assert hamlib.program("rigctld") == "rigctld"
    program.with_suffix("").write_bytes(b"")
    assert hamlib.program("rigctld") == str(program.with_suffix(""))


def test_an_installation_is_updated_with_a_new_installer(installed: Path, tmp_path: Path) -> None:
    with Store(tmp_path / "s.sqlite3") as store:
        newer = Newer("0.3.0", store, lambda: 0)
        assert newer.view()["update"] is None
        (installed / packaged.COMMIT_FILE).unlink()
        assert newer.view()["update"] == UPDATE_LINE


def test_the_address_to_open_on_this_computer(tmp_path: Path) -> None:
    key = tmp_path / "k"
    assert own_url(ApiConfig("127.0.0.1", 8080)) == "http://127.0.0.1:8080/"
    assert own_url(ApiConfig("0.0.0.0", 81, key, key)) == "https://127.0.0.1:81/"
    assert own_url(ApiConfig("::1", 81)) == "http://[::1]:81/"
