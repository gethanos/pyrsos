# SPDX-License-Identifier: AGPL-3.0-or-later
"""Calls to a sound card's driver (decision 0158)."""

import asyncio
import subprocess
import sys
import threading

import pytest

from pyrsos.gateway.sound.aside import aside


def test_what_the_call_gives_or_raises_comes_back() -> None:
    async def go() -> None:
        assert await aside(divmod, 7, 2) == (3, 1)
        with pytest.raises(ZeroDivisionError):
            await aside(divmod, 7, 0)

    asyncio.run(go())


def test_what_nobody_waits_for_any_more_is_given_back() -> None:
    async def go() -> None:
        go_on, given = threading.Event(), list[bool]()
        call = asyncio.create_task(aside(go_on.wait, 5, unwanted=given.append))
        await asyncio.sleep(0.05)
        call.cancel()
        await asyncio.gather(call, return_exceptions=True)
        go_on.set()
        async with asyncio.timeout(5):
            while not given:
                await asyncio.sleep(0.01)
        assert given == [True]

    asyncio.run(go())


def test_a_driver_that_never_answers_does_not_keep_the_program() -> None:
    program = (
        "import asyncio, threading\n"
        "from pyrsos.gateway.sound.aside import aside\n"
        "async def go():\n"
        "    call = asyncio.create_task(aside(threading.Event().wait))\n"
        "    await asyncio.sleep(0.1)\n"
        "    call.cancel()\n"
        "    await asyncio.gather(call, return_exceptions=True)\n"
        "asyncio.run(go())\n"
    )
    assert subprocess.run([sys.executable, "-c", program], timeout=30).returncode == 0
