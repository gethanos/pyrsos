# SPDX-License-Identifier: AGPL-3.0-or-later
"""Package metadata stays consistent with pyproject and the golden vectors."""

import json
import tomllib
from importlib.metadata import version
from pathlib import Path

import pyrsos

ROOT = Path(__file__).resolve().parents[2]


def test_package_version_matches_installed_metadata() -> None:
    assert pyrsos.__version__ == version("pyrsos")


def test_package_version_matches_pyproject() -> None:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyrsos.__version__ == pyproject["project"]["version"]


def test_wire_version_matches_vectors() -> None:
    # spec 1: the wire version restarts at 0x01; the vector file is normative (Guide 1).
    vectors = json.loads((ROOT / "vectors" / "pyrsos-v1-vectors.json").read_text(encoding="utf-8"))
    assert pyrsos.WIRE_VERSION == vectors["wire_version"] == 0x01
