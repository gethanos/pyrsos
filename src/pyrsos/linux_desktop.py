# SPDX-License-Identifier: AGPL-3.0-or-later
"""What ``windows_tray`` is on Windows, on a Linux desktop (decision 0165): notifications in
the place of a flame, since many desktops have no place for one. The page ends the program."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

Item = tuple[str, Callable[[], None]]
LANGUAGE = ("LC_ALL", "LC_MESSAGES", "LANG")  # the first that is set counts


def language() -> str:
    """Of this desktop, in two letters."""
    return next((os.environ[k] for k in LANGUAGE if os.environ.get(k)), "")[:2]


def say(text: str, error: bool = False) -> None:
    icon, urgency = ("dialog-error", "critical") if error else ("pyrsos", "normal")
    _notify("Pyrsos", text, icon, urgency)


def _notify(title: str, text: str, icon: str, urgency: str) -> None:
    command = ["notify-send", "--app-name=Pyrsos", f"--icon={icon}", f"--urgency={urgency}"]
    try:
        subprocess.run([*command, title, text], check=False, timeout=10, capture_output=True)
    except (OSError, subprocess.TimeoutExpired):  # a desktop without them: the log has it
        return


class Tray:
    def __init__(self, icon: Path, tip: str, items: Sequence[Item], end: Item) -> None: ...

    def __enter__(self) -> Tray:
        return self

    def __exit__(self, *_: object) -> None: ...

    def notify(self, title: str, text: str) -> None:
        _notify(title, text, "pyrsos", "normal")
