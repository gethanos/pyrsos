# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pyrsos as its installer puts it on a Windows computer (decision 0162): a folder with a
Python of its own, Hamlib, and a file that names the commit it was built from."""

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
    return "uv run python" if folder() is None else f'& "{sys.executable}"'
