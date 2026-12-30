# SPDX-License-Identifier: AGPL-3.0-or-later
"""How the operator, or the system, ends the gateway."""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import signal
import sys
import threading
from collections.abc import Callable, Iterator
from functools import cache
from typing import Any

_from_the_page = False  # whether the page may end the program


def page_may_end() -> None:
    """The program was started by an icon, so that no terminal is there to end it in."""
    global _from_the_page
    _from_the_page = True


def from_the_page() -> bool:
    return _from_the_page


def end_soon() -> None:
    """As Ctrl-C would, once the page has its answer."""
    asyncio.get_running_loop().call_later(0.3, signal.raise_signal, signal.SIGINT)


CLOSED, LOGGED_OFF, SHUT_DOWN = 2, 5, 6  # what Windows tells a program in a console


@contextlib.contextmanager
def on_signal(ended: asyncio.Event) -> Iterator[None]:
    """Whatever asks the gateway to end sets ``ended`` meanwhile: SIGINT and SIGTERM, and on
    Windows Ctrl-C, Ctrl-Break, and the end of the console window or of the session. The
    gateway takes them itself, so that its own shutdown always runs: the web server's
    handling of them differs between its versions."""
    with _windows(ended) if sys.platform == "win32" else _posix(ended):
        yield


@contextlib.contextmanager
def _posix(ended: asyncio.Event) -> Iterator[None]:
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, ended.set)
    try:
        yield
    finally:
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.remove_signal_handler(sig)


@contextlib.contextmanager
def _windows(ended: asyncio.Event) -> Iterator[None]:
    loop = asyncio.get_running_loop()

    def end(*_: object) -> None:
        with contextlib.suppress(RuntimeError):  # the loop has ended already
            loop.call_soon_threadsafe(ended.set)

    signals = (signal.SIGINT, signal.SIGBREAK)  # type: ignore[attr-defined,unused-ignore]
    before = [signal.signal(sig, end) for sig in signals]
    _watch_the_console()
    _closing.append(end)
    try:
        yield
    finally:
        _closing.remove(end)
        for sig, handler in zip(signals, before, strict=True):
            signal.signal(sig, handler)


_closing: list[Callable[[], None]] = []  # who is told that the console ends, the last one


def _console_ends(what: int) -> bool:
    """Windows ends the program as soon as this returns, and after some seconds in any case:
    it waits, on a thread of Windows' own, while the gateway shuts down."""
    if what not in (CLOSED, LOGGED_OFF, SHUT_DOWN) or not _closing:
        return False  # Ctrl-C and Ctrl-Break come as signals
    _closing[-1]()
    threading.Event().wait()
    return True


@cache
def _watch_the_console() -> Any:
    """Once, and never taken back: Windows holds a lock while the handler runs, and taking a
    handler back waits for that lock, so the gateway stood still in the middle of its end
    (decision 0158)."""
    handler = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint32)(_console_ends)  # type: ignore[attr-defined,unused-ignore]
    ctypes.WinDLL("kernel32").SetConsoleCtrlHandler(handler, True)  # type: ignore[attr-defined,unused-ignore]
    return handler  # kept for as long as the program runs


__all__ = ["end_soon", "from_the_page", "on_signal", "page_may_end"]
