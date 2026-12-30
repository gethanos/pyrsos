# SPDX-License-Identifier: AGPL-3.0-or-later
"""Whole stations on the real modem, over the audio channel in virtual time (T7.5).

The station runtime and the simulated radio are those of ``tests.sim_runtime``;
the modem is the Pyrsos-DATAC adapter on the bench of decision 0111."""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import cast

from pyrsos.adapters.datac import profile
from pyrsos.adapters.datac.adapter import DatacAdapter
from pyrsos.gateway.link import fitted
from pyrsos.gateway.txcontrol import DutyCycle, SimRadio, TxController, TxPolicy
from pyrsos.link_api import TxJob
from pyrsos.sim.audiobench import AudioBench
from pyrsos.sim.clock import StationClock
from pyrsos.sim.station import SimAdapter
from pyrsos.transport.halves import HalfHistory
from pyrsos.transport.runtime import RuntimeConfig, StationRuntime
from tests.sim_runtime import BAND_HZ, CHANNEL_PROFILE, SimPort, for_the_modem, run_now


class DatacPort(SimPort):
    """The port of the simulated station, with this adapter's airtimes."""

    def burst_ms(self, frames: tuple[bytes, ...], robust: bool) -> int:
        return self.adapter.estimated_ms(TxJob(frames, robust=robust, pollable_last=False))


@dataclass
class DatacStation:
    runtime: StationRuntime
    adapter: DatacAdapter
    port: DatacPort


def datac_station(
    bench: AudioBench,
    config: RuntimeConfig,
    offset_ms: int = 0,
    modes: frozenset[int] = frozenset(profile.MODES),
) -> DatacStation:
    sim, name = bench.sim, config.station.callsign
    clock = StationClock(sim, offset_ms)
    device = bench.device(name, clock)
    adapter = DatacAdapter(clock, device, lambda call: sim.schedule(sim.now_ms, call))
    adapter.permit(modes)
    device.listener = adapter
    policy = TxPolicy(
        frozenset({CHANNEL_PROFILE}), {CHANNEL_PROFILE: (BAND_HZ,)}, DutyCycle(11_000, 0.9)
    )
    controller = TxController(clock, sim, SimRadio(), policy)
    adapter.sim = sim  # type: ignore[attr-defined]  # the port reads the time there
    port = DatacPort(cast(SimAdapter, adapter), controller)
    halves = HalfHistory(clock.monotonic_ms, clock.utc_s, None, first_run=True)
    runtime = StationRuntime(
        fitted(for_the_modem(config), adapter.capabilities),
        clock,
        sim,
        port,
        random.Random(f"{sim.seed}:{name}"),
        halves,
    )
    port.runtime = runtime
    adapter.link_of = runtime.link_frame
    run_now(adapter.open(profile.PROFILE))
    return DatacStation(runtime, adapter, port)
