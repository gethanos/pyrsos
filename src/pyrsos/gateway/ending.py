# SPDX-License-Identifier: AGPL-3.0-or-later
"""How the operator, or the system, ends the gateway."""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import signal
import sys
import threading
from collections.abc import Iterator
from typing import Any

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
    try:
        with _console_closed(end):
            yield
    finally:
        for sig, handler in zip(signals, before, strict=True):
            signal.signal(sig, handler)


@contextlib.contextmanager
def _console_closed(end: Any) -> Iterator[None]:
    """Windows ends the program as soon as the handler returns, and after some seconds in any
    case: it waits, on a thread of Windows' own, while the gateway shuts down."""

    def handler(what: int) -> bool:
        if what not in (CLOSED, LOGGED_OFF, SHUT_DOWN):
            return False  # Ctrl-C and Ctrl-Break come as signals
        end()
        threading.Event().wait()
        return True

    kept = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint32)(handler)  # type: ignore[attr-defined,unused-ignore]
    change = ctypes.WinDLL("kernel32").SetConsoleCtrlHandler  # type: ignore[attr-defined,unused-ignore]
    change(kept, True)
    try:
        yield
    finally:
        change(kept, False)


__all__ = ["on_signal"]
