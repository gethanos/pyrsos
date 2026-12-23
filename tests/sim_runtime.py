# SPDX-License-Identifier: AGPL-3.0-or-later
"""The stations of the tests: ``pyrsos.demo.simstation``, on the simulated modem or,
with PYRSOS_STATIONS=modem or inside ``the_modem()``, on the real one (K05; decision
0117)."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from pyrsos.demo.simstation import (
    BAND_HZ,
    CHANNEL_PROFILE,
    DIAL_HZ,
    PASSBAND_HZ,
    RuntimeStation,
    SimPort,
    run_now,
)
from pyrsos.demo.simstation import runtime_station as simulated_station
from pyrsos.sim import Simulation
from pyrsos.transport.runtime import RuntimeConfig

_modem: dict[str, Any] | None = {} if os.environ.get("PYRSOS_STATIONS") == "modem" else None


def on_the_modem() -> bool:
    return _modem is not None


@contextmanager
def the_modem(**options: Any) -> Iterator[None]:
    """Stations made in here have the real modem; ``options`` as ``modem_station``'s."""
    global _modem
    before, _modem = _modem, options
    try:
        yield
    finally:
        _modem = before


def runtime_station(sim: Simulation, config: RuntimeConfig, **kw: Any) -> RuntimeStation:
    if _modem is None:
        return simulated_station(sim, config, **kw)
    from pyrsos.demo.modemstation import modem_station

    kw.pop("rate_control", None)  # the modem always chooses its speed
    return modem_station(sim, config, **_modem, **kw)


__all__ = [
    "BAND_HZ",
    "CHANNEL_PROFILE",
    "DIAL_HZ",
    "PASSBAND_HZ",
    "RuntimeStation",
    "SimPort",
    "on_the_modem",
    "run_now",
    "runtime_station",
    "the_modem",
]
