# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the tests of the gateway have in common."""

import pytest

from pyrsos.gateway import station_setup


@pytest.fixture(autouse=True)
def tested(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Mac asks the operator before it transmits (decision 0182): the tests of everything
    else are the same there as on other systems."""
    monkeypatch.setattr(station_setup, "UNTESTED", False)
