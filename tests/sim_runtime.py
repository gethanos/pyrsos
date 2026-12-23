# SPDX-License-Identifier: AGPL-3.0-or-later
"""The stations of the tests: ``pyrsos.demo.simstation``, on the simulated modem or,
with PYRSOS_STATIONS=modem or inside ``the_modem()``, on the real one (K05; decision
0117)."""

import dataclasses
import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from pyrsos.codec import ProfileRef
from pyrsos.codec.tlv import LinkProfiles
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


SIM = ProfileRef(0x8001, 1)
DATAC = ProfileRef(0x8002, 1)


def for_the_modem(config: RuntimeConfig) -> RuntimeConfig:
    """The same station with the real modem's link profile where the tests name the
    simulated one's: a station offers and announces only what its modem has."""

    def renamed(profiles: tuple[ProfileRef, ...]) -> tuple[ProfileRef, ...]:
        return tuple(DATAC if p == SIM else p for p in profiles)

    station = dataclasses.replace(
        config.station, link_profiles=renamed(config.station.link_profiles)
    )
    beacon = config.beacon
    if beacon is not None:
        tlvs = tuple(
            dataclasses.replace(t, profiles=renamed(t.profiles))
            if isinstance(t, LinkProfiles)
            else t
            for t in beacon.tlvs
        )
        beacon = dataclasses.replace(beacon, tlvs=tlvs)
    return dataclasses.replace(config, station=station, beacon=beacon)


def runtime_station(sim: Simulation, config: RuntimeConfig, **kw: Any) -> RuntimeStation:
    if _modem is None:
        return simulated_station(sim, config, **kw)
    from pyrsos.demo.modemstation import modem_station

    kw.pop("rate_control", None)  # the modem always chooses its speed
    return modem_station(sim, for_the_modem(config), **_modem, **kw)


__all__ = [
    "BAND_HZ",
    "CHANNEL_PROFILE",
    "DIAL_HZ",
    "PASSBAND_HZ",
    "RuntimeStation",
    "SIM",
    "SimPort",
    "for_the_modem",
    "on_the_modem",
    "run_now",
    "runtime_station",
    "the_modem",
]
