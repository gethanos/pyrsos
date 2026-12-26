# SPDX-License-Identifier: AGPL-3.0-or-later
"""The stations of the tests: ``pyrsos.demo.simstation``, on the simulated modem or,
with PYRSOS_STATIONS=modem or inside ``the_modem()``, on the real one (K05; decision
0117). PYRSOS_STATIONS=narrow: on the same in its narrow modes (decision 0137), and
PYRSOS_STATIONS=ardop: on ARDOP, the modem of the tests alone (decision 0121)."""

import dataclasses
import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from pyrsos.adapters.sim.profile import capabilities as sim_capabilities
from pyrsos.codec import ProfileRef
from pyrsos.codec.tlv import LinkProfiles
from pyrsos.demo.simstation import (
    BAND_HZ,
    CHANNEL_PROFILE,
    DIAL_HZ,
    PASSBAND_HZ,
    RuntimeStation,
    SimPort,
)
from pyrsos.demo.simstation import runtime_station as simulated_station
from pyrsos.gateway.txcontrol import run_now
from pyrsos.sim import Simulation
from pyrsos.sim.station import PTT_ON_MS
from pyrsos.transport.runtime import RuntimeConfig


def _chosen(stations: str) -> dict[str, Any] | None:
    """The options of ``modem_station`` for PYRSOS_STATIONS; None: the simulated modem."""
    if stations == "ardop":
        from tests.ardop import ARDOP

        return {"modem": ARDOP}
    return {"": None, "modem": {}, "narrow": {"narrow": True}}[stations]


_modem = _chosen(os.environ.get("PYRSOS_STATIONS", ""))


def on_the_modem() -> bool:
    return _modem is not None


@contextmanager
def the_modem(**options: Any) -> Iterator[None]:
    """Stations made in here have a real modem, the one chosen for the run if there is one;
    ``options`` as ``modem_station``'s."""
    global _modem
    before, _modem = _modem, {**(_modem or {}), **options}
    try:
        yield
    finally:
        _modem = before


SIM = ProfileRef(0x8001, 1)
DATAC = ProfileRef(0x8002, 1)
SIM_BURST_MS = sim_capabilities().robust_burst_ms


def waits(ms: int) -> int:
    """How long to wait for bursts to cross that take ``ms`` on the simulated modem: as
    much longer on another one as its robust burst is."""
    if _modem is None:
        return ms
    from pyrsos.adapters.datac.profile import MODES, NARROW_MODE
    from pyrsos.demo.modemstation import DATAC as FIRST

    burst_ms = _modem.get("modem", FIRST).robust_burst_ms
    if _modem.get("narrow"):
        burst_ms = MODES[NARROW_MODE].burst_ms
    return ms * max(burst_ms, SIM_BURST_MS) // SIM_BURST_MS


def for_the_modem(config: RuntimeConfig, profile: ProfileRef = DATAC) -> RuntimeConfig:
    """The same station with the real modem's link profile where the tests name the
    simulated one's: a station offers and announces only what its modem has."""

    def renamed(profiles: tuple[ProfileRef, ...]) -> tuple[ProfileRef, ...]:
        return tuple(profile if p == SIM else p for p in profiles)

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


def keyed_to_air_ms() -> int:
    """From keying the radio to the start of the burst."""
    if _modem is None:
        return PTT_ON_MS
    from pyrsos.adapters.datac import profile
    from pyrsos.sim.audiobench import OUTPUT_LATENCY_MS

    return profile.PTT_ON_MS + OUTPUT_LATENCY_MS


def runtime_station(sim: Simulation, config: RuntimeConfig, **kw: Any) -> RuntimeStation:
    if _modem is None:
        return simulated_station(sim, config, **kw)
    from pyrsos.demo.modemstation import modem_station

    kw.pop("rate_control", None)  # the modem always chooses its speed
    profile = _modem["modem"].profile if "modem" in _modem else DATAC
    return modem_station(sim, for_the_modem(config, profile), **_modem, **kw)


__all__ = [
    "BAND_HZ",
    "CHANNEL_PROFILE",
    "DIAL_HZ",
    "PASSBAND_HZ",
    "RuntimeStation",
    "SIM",
    "SimPort",
    "for_the_modem",
    "keyed_to_air_ms",
    "on_the_modem",
    "run_now",
    "runtime_station",
    "the_modem",
    "waits",
]
