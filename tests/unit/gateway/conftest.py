# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the tests of the gateway have in common."""

import pytest

from pyrsos.gateway import station_setup

# What a gateway in a process of its own says once its radio is ready.
AT_THE_START = "not_confirmed" if station_setup.UNTESTED else "ok"


@pytest.fixture(autouse=True)
def tested(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Mac asks the operator before it transmits (decision 0182): the tests of everything
    else are the same there as on other systems."""
    monkeypatch.setattr(station_setup, "UNTESTED", False)
