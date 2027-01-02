# SPDX-License-Identifier: AGPL-3.0-or-later
"""What ``windows_tray`` is on Windows, on macOS (decision 0184). The flame in the Dock and its
menu belong to the app, ``tools/installer/mac/app.c``, which starts this program with a pipe
at its standard input. When the app is gone, even killed, the pipe ends, and so does this."""

from __future__ import annotations

import os
import stat
import subprocess
import threading
from collections.abc import Callable, Sequence
from pathlib import Path

Item = tuple[str, Callable[[], None]]
NOTIFY = "on run {title, what}\ndisplay notification what with title title\nend run"
SAY = (
    "on run {what, kind}\ntell me to activate\n"
    'if kind is "error" then\ndisplay alert "Pyrsos" message what as critical\n'
    'else\ndisplay alert "Pyrsos" message what\nend if\nend run'
)


def language() -> str:
    """Of this Mac, in two letters, as the app found it."""
    return os.environ.get("PYRSOS_LANGUAGE", "")[:2]


def _osascript(script: str, *texts: str, timeout_s: float | None = None) -> None:
    try:
        subprocess.run(
            ["/usr/bin/osascript", "-e", script, *texts],
            check=False,
            timeout=timeout_s,
            capture_output=True,
        )
    except (OSError, subprocess.TimeoutExpired):  # the log has it too
        return


def say(text: str, error: bool = False) -> None:
    """Until the operator has pressed OK."""
    _osascript(SAY, text, "error" if error else "")


class Tray:
    def __init__(self, icon: Path, tip: str, items: Sequence[Item], end: Item) -> None:
        self._end = end[1]

    def __enter__(self) -> Tray:
        if stat.S_ISFIFO(os.fstat(0).st_mode):
            threading.Thread(target=self._end_with_the_app, name="app", daemon=True).start()
        return self

    def __exit__(self, *_: object) -> None: ...

    def _end_with_the_app(self) -> None:
        while os.read(0, 1_024):
            pass
        self._end()

    def notify(self, title: str, text: str) -> None:
        _osascript(NOTIFY, title, text, timeout_s=10)
