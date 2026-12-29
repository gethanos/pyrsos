# SPDX-License-Identifier: AGPL-3.0-or-later
"""How the gateway hears that it is to end (decision 0155)."""

import asyncio
import ctypes
import signal
import sys
import threading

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


@pytest.mark.skipif(sys.platform != "win32", reason="the window of a console on Windows")
def test_a_window_that_is_closed_ends_it_and_windows_waits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kept = []
    real = ctypes.WINFUNCTYPE  # type: ignore[attr-defined,unused-ignore]

    def kind(*types: object) -> object:
        made = real(*types)

        def keep(function: object) -> object:
            kept.append(function)
            return made(function)

        return keep

    monkeypatch.setattr(ctypes, "WINFUNCTYPE", kind)

    async def go() -> None:
        ended = asyncio.Event()
        with ending.on_signal(ended):
            (handler,) = kept
            assert not handler(0)  # Ctrl-C comes as a signal
            assert not ended.is_set()
            waits = threading.Thread(target=handler, args=(ending.CLOSED,), daemon=True)
            waits.start()
            await asyncio.wait_for(ended.wait(), 5)
            await asyncio.sleep(0.1)
            assert waits.is_alive()

    asyncio.run(go())
