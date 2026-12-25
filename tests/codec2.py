# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that run the modem library skip on a platform it does not come for
(decision 0135), except where PYRSOS_REQUIRE_CODEC2 is set, as in CI: there a
missing library fails them, so they cannot drop out unnoticed (as 0085 for Hamlib)."""

import os

import pytest

from pyrsos.adapters.datac.codec2 import library_path

REQUIRED = os.environ.get("PYRSOS_REQUIRE_CODEC2") == "1"

needs_codec2 = pytest.mark.skipif(
    library_path() is None and not REQUIRED, reason="no modem library for this platform"
)
