# SPDX-License-Identifier: AGPL-3.0-or-later
"""Calls to a sound card's driver, away from the event loop (decision 0158)."""

from __future__ import annotations

import asyncio
import contextlib
import threading
from collections.abc import Callable
from typing import Any


async def aside[T](
    call: Callable[..., T], *arguments: Any, unwanted: Callable[[T], object] | None = None
) -> T:
    """``call`` on a thread of its own. A driver may never answer, and the program has to be
    able to end all the same, which it cannot with a thread of the event loop's own.
    ``unwanted`` gets what the call gave when nobody waits for it any more."""
    loop = asyncio.get_running_loop()
    done: asyncio.Future[T] = loop.create_future()

    def gave(result: T) -> None:
        if not done.done():
            done.set_result(result)
        elif unwanted is not None:
            unwanted(result)

    def failed(error: BaseException) -> None:
        if not done.done():
            done.set_exception(error)

    def run() -> None:
        with contextlib.suppress(RuntimeError):  # the event loop has closed
            try:
                result = call(*arguments)
            except BaseException as e:
                loop.call_soon_threadsafe(failed, e)
            else:
                loop.call_soon_threadsafe(gave, result)

    threading.Thread(target=run, name="sound card", daemon=True).start()
    return await done


__all__ = ["aside"]
