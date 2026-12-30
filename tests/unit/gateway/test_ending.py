# SPDX-License-Identifier: AGPL-3.0-or-later
"""How the gateway hears that it is to end (decision 0155)."""

import asyncio
import signal
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from pyrsos.gateway import ending


def test_a_signal_ends_it_and_the_handlers_are_put_back() -> None:
    async def go() -> None:
        before = signal.getsignal(signal.SIGINT)
        ended = asyncio.Event()
        with ending.on_signal(ended):
            assert not ended.is_set()
            signal.raise_signal(signal.SIGINT)
            await asyncio.wait_for(ended.wait(), 5)
        if sys.platform == "win32":  # elsewhere the event loop leaves Python's own
            assert signal.getsignal(signal.SIGINT) == before

    asyncio.run(go())


# What Windows does when the window is closed, by its own routine: the handlers run on a
# thread of Windows' own, which holds a lock meanwhile.
CLOSED_BY_WINDOWS = """
import asyncio, ctypes, os, threading
from pyrsos.gateway import ending

async def go():
    first, ended = asyncio.Event(), asyncio.Event()
    with ending.on_signal(first):
        pass  # as setup mode does before the station runs
    with ending.on_signal(ended):
        routine = ctypes.WinDLL("kernelbase").CtrlRoutine
        routine.argtypes = [ctypes.c_void_p]
        threading.Thread(target=routine, args=(ending.CLOSED,), daemon=True).start()
        await asyncio.wait_for(ended.wait(), 5)
    await asyncio.sleep(0.5)
    print("shut down in its own order", first.is_set(), flush=True)
    os._exit(0)

asyncio.run(go())
"""


@pytest.mark.skipif(sys.platform != "win32", reason="the window of a console on Windows")
def test_a_window_that_is_closed_leaves_the_gateway_its_time() -> None:
    # Decision 0158: the gateway stood still here, until Windows ended it.
    done = subprocess.run(
        [sys.executable, "-c", CLOSED_BY_WINDOWS], capture_output=True, text=True, timeout=30
    )
    assert done.stdout.strip() == "shut down in its own order False", done.stderr


def test_the_console_ends_whoever_runs_last(monkeypatch: pytest.MonkeyPatch) -> None:
    told: list[str] = []

    class Waits(threading.Event):
        def wait(self, timeout: float | None = None) -> bool:
            told.append("waits")
            return True

    monkeypatch.setattr(ending, "threading", SimpleNamespace(Event=Waits))
    monkeypatch.setattr(ending, "_closing", [lambda: told.append("a"), lambda: told.append("b")])
    assert not ending._console_ends(0) and not told  # Ctrl-C comes as a signal
    assert ending._console_ends(ending.CLOSED) and told == ["b", "waits"]
    ending._closing.clear()
    assert not ending._console_ends(ending.CLOSED)  # nobody runs: Windows ends the program


def test_what_the_page_asks_ends_the_gateway_as_ctrl_c_does() -> None:
    async def go() -> None:
        ended = asyncio.Event()
        with ending.on_signal(ended):
            ending.end_soon()
            assert not ended.is_set()  # the page gets its answer first
            await asyncio.wait_for(ended.wait(), 5)

    asyncio.run(go())
