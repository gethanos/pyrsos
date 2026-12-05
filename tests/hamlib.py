# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that run the installed Hamlib skip where it is missing, except where
PYRSOS_REQUIRE_HAMLIB is set, as in CI: there a missing Hamlib fails them, so
they cannot drop out unnoticed (decision 0085)."""

import os
import shutil

import pytest

INSTALLED = shutil.which("rigctl") is not None and shutil.which("rigctld") is not None
REQUIRED = os.environ.get("PYRSOS_REQUIRE_HAMLIB") == "1"

needs_hamlib = pytest.mark.skipif(
    not INSTALLED and not REQUIRED, reason="Hamlib (rigctl, rigctld) is not installed"
)
