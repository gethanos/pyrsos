# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pyrsos as its installer puts it on a Windows computer (decision 0162), its package on a
Linux one (0166), or as the app on a Mac (0184): a folder with a Python of its own, and a file
that names the commit it was built from. On Windows and macOS it holds Hamlib too."""

from __future__ import annotations

import sys
from pathlib import Path

COMMIT_FILE = "pyrsos-commit.txt"


def folder() -> Path | None:
    """The folder of the installation; None where Pyrsos was not installed so."""
    place = Path(sys.prefix).parent
    return place if (place / COMMIT_FILE).is_file() else None


def commit() -> str | None:
    place = folder()
    return None if place is None else (place / COMMIT_FILE).read_text("ascii").strip()


def python() -> str:
    """How a command of Pyrsos begins in a terminal: in PowerShell, if it was installed."""
    if folder() is None:
        return "uv run python"
    return f'& "{sys.executable}"' if sys.platform == "win32" else sys.executable
