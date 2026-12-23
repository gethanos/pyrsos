# SPDX-License-Identifier: AGPL-3.0-or-later
"""The simulated station of ``simstation`` with the real modem in it (T7.6).

The station, its transmit controller and its radio are the same. The modem is the
Pyrsos-DATAC adapter, and its sound travels over the simulator's own channel
(``ScenarioBench``), in virtual time. So whatever runs on simulated stations runs
on this one too, and nothing above the adapter knows the difference (K05).

It needs the codec2 library and NumPy (the ``modem`` extra).
"""

from __future__ import annotations

from dataclasses import replace
from functools import partial
from typing import cast

from pyrsos.adapters.datac import profile
from pyrsos.adapters.datac.adapter import DatacAdapter
from pyrsos.demo.simstation import CHANNEL_PROFILE, RuntimeStation, SimPort, assemble
from pyrsos.gateway.txcontrol import SimRadio, run_now
from pyrsos.link_api import AdapterEvent, JobEvent, JobState, ProfileRef, RxFrame, TxJob
from pyrsos.sim.audio import Multipath
from pyrsos.sim.audiobench import ScenarioBench
from pyrsos.sim.clock import StationClock
from pyrsos.sim.runner import Simulation
from pyrsos.sim.station import PTT_OFF_MS, SimAdapter
from pyrsos.transport.halves import HalfStore
from pyrsos.transport.runtime import RuntimeConfig

SETTLE_MS = 500  # after a retune (decision 0099)


class ModemPort(SimPort):
    """The port of the simulated station, for the modem's modes and dial."""

    bench: ScenarioBench
    rx_late_ms: int = 0  # an undeclared timing error on received frames (Q04)
    frames: tuple[bytes, ...] = ()  # of the job under way, for the capture

    @property
    def modem(self) -> DatacAdapter:
        return cast(DatacAdapter, self.adapter)

    def attached(self) -> None:
        """The modem says for itself whether the channel is busy, once it has listened."""
        assert self.runtime is not None
        self.modem.link_of = self.runtime.link_frame
        self._permit()
        run_now(self.modem.open(self.modem.capabilities.profiles[0]))

    def _permit(self) -> None:
        """The modes that fit the station's channel where the dial is (decision 0116
        point 8)."""
        policy = self.controller.policy
        self.modem.permit(
            frozenset(
                mode
                for mode, m in profile.MODES.items()
                if policy.in_band(CHANNEL_PROFILE, self.dial_hz, m.audio_hz)
            )
        )

    def passband_hz(self, job: TxJob) -> tuple[int, int]:
        return self.modem.audio_hz(job)

    def on_air_ms(self, frame: bytes, robust: bool) -> int:
        return self.modem.airtime_ms(TxJob((frame,), robust=robust, pollable_last=False))

    def retune(self, dial_hz: int) -> None:
        sim, name = self.bench.sim, self.bench_name
        released = self.bench.sent_until.get(name, -PTT_OFF_MS) + PTT_OFF_MS
        if self._job is not None or sim.now_ms < released:  # not before PTT is off
            sim.schedule(max(sim.now_ms + PTT_OFF_MS, released), partial(self.retune, dial_hz))
            return
        if self.fail_retune is not None and self.fail_retune(dial_hz):
            sim.schedule(sim.now_ms, partial(self._retuned, False))
            return
        sim.channel.tune(name, dial_hz, sim.now_ms, SETTLE_MS)
        self.dial_hz = dial_hz
        self._permit()
        sim.capture.add(t=sim.now_ms, station=name, dir="tune", dial=dial_hz, settle_ms=SETTLE_MS)
        self.bench.retuned(name)
        self.modem.retuned()
        sim.schedule(sim.now_ms + SETTLE_MS, partial(self._retuned, True))

    @property
    def bench_name(self) -> str:
        assert self.runtime is not None
        return self.runtime.cfg.station.callsign

    def transmit(self, frames: tuple[bytes, ...], robust: bool) -> tuple[str, int | None] | None:
        self.frames = frames
        return super().transmit(frames, robust)

    def on_event(self, event: AdapterEvent) -> None:
        if isinstance(event, JobEvent) and event.state is JobState.TX_STARTED:
            for frame in self.frames:
                self._capture("tx", frame, self.modem.playing_mode)
        elif isinstance(event, RxFrame):
            self._capture("rx", event.data, event.mode)
            if self.rx_late_ms:
                sim = self.bench.sim
                now = self.modem.clock.monotonic_ms
                late = super().on_event
                sim.schedule(
                    sim.now_ms + self.rx_late_ms, lambda: late(replace(event, at_ms=now()))
                )
                return
        super().on_event(event)

    def _capture(self, direction: str, frame: bytes, mode: int) -> None:
        sim = self.bench.sim
        sim.capture.add(
            t=sim.now_ms,
            station=self.bench_name,
            clock=self.modem.clock.monotonic_ms(),
            dir=direction,
            mode=mode,
            frame=frame.hex().upper(),
        )


def bench_of(sim: Simulation, multipath: Multipath | None = None) -> ScenarioBench:
    """The one bench of a simulation, made with its first station."""
    bench = getattr(sim, "modem_bench", None)
    if bench is None:
        bench = ScenarioBench(sim, multipath)
        sim.modem_bench = bench  # type: ignore[attr-defined]
    return cast(ScenarioBench, bench)


def modem_station(
    sim: Simulation,
    config: RuntimeConfig,
    *,
    offset_ms: int = 0,
    drift_ppm: int = 0,
    duty_fraction: float = 0.5,
    half_store: HalfStore | None = None,
    utc_base_s: int | None = None,
    radio: SimRadio | None = None,
    timing_uncertainty_ms: int | None = None,
    rx_late_ms: int = 0,
    multipath: Multipath | None = None,
    link_profiles: tuple[ProfileRef, ...] | None = None,
) -> RuntimeStation:
    """As ``simstation.runtime_station``, with the real modem. ``multipath``: how every
    path of the simulation fades, as its first station has it."""
    name = config.station.callsign
    bench = bench_of(sim, multipath)
    clock = StationClock(sim, offset_ms, drift_ppm, utc_base_s)
    sim.channel.attach(name)
    device = bench.device(name, clock)
    adapter = DatacAdapter(clock, device, lambda call: sim.schedule(sim.now_ms, call))
    device.listener = adapter
    adapter.sim = sim  # type: ignore[attr-defined]  # where the port reads the time
    if timing_uncertainty_ms is not None:  # a device that knows its times less well
        t = timing_uncertainty_ms
        timing = replace(
            adapter.capabilities.timing, tx_uncertainty_ms=t, rx_uncertainty_ms=t, measured=False
        )
        adapter.capabilities = replace(adapter.capabilities, timing=timing)
    if link_profiles is not None:
        adapter.capabilities = replace(adapter.capabilities, profiles=link_profiles)
    port = type("Port", (ModemPort,), {"bench": bench, "rx_late_ms": rx_late_ms})
    return assemble(
        sim,
        config,
        cast(SimAdapter, adapter),
        port,
        duty_fraction=duty_fraction,
        half_store=half_store,
        radio=radio,
    )
