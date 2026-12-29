# SPDX-License-Identifier: AGPL-3.0-or-later
"""Whether there is a newer Pyrsos (decision 0149).

The gateway asks once a day until the operator turns that off, and when he presses the
button. It asks GitHub for the list of releases and says nothing about the station. It
installs nothing."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import sys
import urllib.request
from collections.abc import Callable
from typing import Any

from pyrsos.gateway import packaged
from pyrsos.gateway.store import Store

log = logging.getLogger("pyrsos.gateway")

RELEASES = "https://api.github.com/repos/gethanos/pyrsos/releases?per_page=10"
NOTES = "https://github.com/gethanos/pyrsos/releases/tag/v"
TOOLS = "https://raw.githubusercontent.com/gethanos/pyrsos/main/tools"
UPDATE_LINE = (
    'powershell -ExecutionPolicy ByPass -c "& ([scriptblock]::Create((irm'
    f' {TOOLS}/try.ps1))) station"'
    if sys.platform == "win32"
    else f"curl -LsSf {TOOLS}/try.sh | sh -s station"
)
DAY_MS = 86_400_000
AGAIN_MS = 3_600_000  # after a look of its own that had no answer
WAIT_S = 10
ANSWER_MAX = 2_000_000

Version = tuple[int, int, int]


def ask_github() -> bytes:
    """Blocks for up to some seconds: not for the event loop."""
    request = urllib.request.Request(
        RELEASES, headers={"User-Agent": "pyrsos", "Accept": "application/vnd.github+json"}
    )
    with urllib.request.urlopen(request, timeout=WAIT_S) as answer:
        return bytes(answer.read(ANSWER_MAX))


def version_of(text: object) -> Version | None:
    found = re.fullmatch(r"v?(\d{1,4})\.(\d{1,4})\.(\d{1,4})", text) if type(text) is str else None
    return None if found is None else (int(found[1]), int(found[2]), int(found[3]))


def latest(answer: bytes) -> Version:
    """The highest version in GitHub's list; ValueError if it has none."""
    releases = json.loads(answer)
    if not isinstance(releases, list):
        raise ValueError("not a list of releases")
    found = [version_of(r.get("tag_name")) for r in releases if isinstance(r, dict)]
    return max(v for v in found if v is not None)


class Newer:
    """What was found, for the page. ``ask`` gets the list of releases."""

    def __init__(
        self,
        version: str,
        store: Store,
        now_ms: Callable[[], int],
        ask: Callable[[], bytes] = ask_github,
    ) -> None:
        self._version, self._store, self._now, self._ask = version, store, now_ms, ask
        self._latest: Version | None = None
        self._asked_ms: int | None = None
        self._answered = True  # the last time
        self._one = asyncio.Lock()

    async def look(self) -> None:
        async with self._one:
            await self._look()

    async def look_if_due(self) -> None:
        """The look of the day, unless the operator has turned them off."""
        async with self._one:
            if self._store.looks_daily() and self._due():
                await self._look()

    def look_daily(self, daily: bool) -> None:
        self._store.set_looks_daily(daily)

    def _due(self) -> bool:
        wait = DAY_MS if self._answered else AGAIN_MS
        return self._asked_ms is None or self._now() - self._asked_ms >= wait

    async def _look(self) -> None:
        self._asked_ms = self._now()
        try:
            self._latest = latest(await asyncio.to_thread(self._ask))
            self._answered = True
        except (OSError, ValueError) as e:  # no internet is no fault of the station
            self._answered = False
            log.info("could not look for a newer version: %s", e)

    def view(self) -> dict[str, Any]:
        """``newer`` is None as long as nothing is known."""
        own, found = version_of(self._version), self._latest
        text = None if found is None else ".".join(map(str, found))
        return {
            "daily": self._store.looks_daily(),
            "answered": self._answered,
            "newer": None if own is None or found is None else found > own,
            "latest": text,
            "notes": None if text is None else NOTES + text,
            # None: with a new installer, from the page of the notes
            "update": UPDATE_LINE if packaged.folder() is None else None,
        }
