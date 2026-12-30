# SPDX-License-Identifier: AGPL-3.0-or-later
"""The simulated station of ``simstation`` with a real modem in it (T7.6).

The station, its transmit controller and its radio are the same. The modem is the
Pyrsos-DATAC adapter unless a test brings another (``Modem``), and its sound travels
over the simulator's own channel (``ScenarioBench``), in virtual time. So whatever
runs on simulated stations runs on this one too, and nothing above the adapter knows
the difference (K05).

It needs the modem library and NumPy (the ``modem`` extra).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from functools import partial
from typing import Protocol, cast

from pyrsos.adapters.datac import profile
from pyrsos.adapters.datac.adapter import DatacAdapter
from pyrsos.demo.simstation import CHANNEL_PROFILE, RuntimeStation, SimPort, assemble
from pyrsos.gateway.txcontrol import SimRadio, run_now
from pyrsos.link_api import (
    AdapterCapabilities,
    AdapterEvent,
    Clock,
    JobEvent,
    JobState,
    LinkFrame,
    ModemAdapter,
    ProfileRef,
    RxFrame,
    TxJob,
)
from pyrsos.sim.audio import Multipath
from pyrsos.sim.audiobench import ScenarioBench
from pyrsos.sim.clock import StationClock
from pyrsos.sim.modemmodel import ModelAdapter, ModelBench, ModemFigures
from pyrsos.sim.runner import Simulation
from pyrsos.sim.station import PTT_OFF_MS, SimAdapter
from pyrsos.transport.halves import HalfStore
from pyrsos.transport.runtime import RuntimeConfig

SETTLE_MS = 500  # after a retune (decision 0099)
MAX_KEYDOWN_MS = 30_000  # the gateway's own default


class SoundModem(ModemAdapter, Protocol):
    """What the station needs of an adapter that works on sound."""

    clock: Clock
    capabilities: AdapterCapabilities
    link_of: Callable[[bytes], LinkFrame | None] | None

    @property
    def playing_mode(self) -> int: ...
    @property
    def busy(self) -> bool: ...
    def permit(self, modes: frozenset[int]) -> None: ...
    def audio_hz(self, job: TxJob) -> tuple[int, int]: ...
    def airtime_ms(self, job: TxJob) -> int: ...
    def estimated_ms(self, job: TxJob) -> int: ...
    def heard(self, audio: bytes, at_ms: int) -> None: ...
    def retuned(self) -> None: ...
    def prepare(self, job: TxJob) -> None: ...


@dataclass(frozen=True, slots=True)
class Modem:
    """A modem that a station can have."""

    profile: ProfileRef
    adapter: Callable[..., SoundModem]  # of a clock, a device and a way to defer a call
    bands_hz: Mapping[int, tuple[int, int]]  # what each mode occupies above the dial
    robust_burst_ms: int  # as its adapter declares it
    tail_ms: int = ScenarioBench.TAIL_MS  # how long it must hear the channel after a burst


DATAC = Modem(
    profile.PROFILE,
    DatacAdapter,
    {mode: m.audio_hz for mode, m in profile.MODES.items()},
    profile.PTT_ON_MS + profile.MODES[profile.ROBUST_MODE].burst_ms,
)


class ModemPort(SimPort):
    """The port of the simulated station, for the modem's modes and dial."""

    bench: ScenarioBench | ModelBench
    bands_hz: Mapping[int, tuple[int, int]]
    narrow_only: bool = False  # the operator's setting (decision 0137)
    rx_late_ms: int = 0  # an undeclared timing error on received frames (Q04)
    frames: tuple[bytes, ...] = ()  # of the job under way, for the capture

    @property
    def modem(self) -> SoundModem:
        return cast(SoundModem, self.adapter)

    def prepare(self, job: TxJob) -> None:
        self.modem.prepare(job)

    def attached(self) -> None:
        """The modem says for itself whether the channel is busy, once it has listened."""
        assert self.runtime is not None
        self.modem.link_of = self.runtime.link_frame
        self._permit()
        run_now(self.modem.open(self.modem.capabilities.profiles[0]))

    def _permit(self) -> None:
        """The modes that fit the station's channel where the dial is (decision 0116
        point 8), of those the operator allows."""
        policy = self.controller.policy
        self.modem.permit(
            frozenset(
                mode
                for mode, band_hz in self.bands_hz.items()
                if policy.in_band(CHANNEL_PROFILE, self.dial_hz, band_hz)
                and (mode in profile.NARROW_BURSTS or not self.narrow_only)
            )
        )
        assert self.runtime is not None
        self.runtime.link_changed(self.modem.capabilities)

    def passband_hz(self, job: TxJob) -> tuple[int, int]:
        return self.modem.audio_hz(job)

    def burst_ms(self, frames: tuple[bytes, ...], robust: bool) -> int:
        return self.modem.estimated_ms(TxJob(frames, robust=robust, pollable_last=False))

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


def bench_of(
    sim: Simulation, multipath: Multipath | None = None, tail_ms: int = ScenarioBench.TAIL_MS
) -> ScenarioBench:
    """The one bench of a simulation, made with its first station."""
    bench = getattr(sim, "modem_bench", None)
    if bench is None:
        bench = ScenarioBench(sim, multipath, tail_ms)
        sim.modem_bench = bench  # type: ignore[attr-defined]
    return cast(ScenarioBench, bench)


def model_of(sim: Simulation, figures: ModemFigures) -> ModelBench:
    """The same for the model of the modem."""
    bench = getattr(sim, "modem_bench", None)
    if bench is None:
        bench = ModelBench(sim, figures)
        sim.modem_bench = bench  # type: ignore[attr-defined]
    return cast(ModelBench, bench)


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
    modem: Modem = DATAC,
    figures: ModemFigures | None = None,
    narrow: bool = False,
) -> RuntimeStation:
    """As ``simstation.runtime_station``, with a real modem. ``multipath``: how every
    path of the simulation fades, as its first station has it. ``figures``: with the model
    of Pyrsos-DATAC that has them, in place of the sound. ``narrow``: Pyrsos-DATAC keeps to
    its narrow modes."""
    name = config.station.callsign
    clock = StationClock(sim, offset_ms, drift_ppm, utc_base_s)
    sim.channel.attach(name)
    bench: ScenarioBench | ModelBench
    adapter: SoundModem

    def soon(call: Callable[[], None]) -> None:
        sim.schedule(sim.now_ms, call)

    if figures is None:
        bench = bench_of(sim, multipath, modem.tail_ms)
        device = bench.device(name, clock)
        adapter = device.listener = modem.adapter(clock, device, soon)
    else:
        bench = model_of(sim, figures)
        model = bench.device(name, clock)
        adapter = model.listener = ModelAdapter(clock, model, soon)
    adapter.sim = sim  # type: ignore[union-attr]  # where the port reads the time
    if timing_uncertainty_ms is not None:  # a device that knows its times less well
        t = timing_uncertainty_ms
        timing = replace(
            adapter.capabilities.timing, tx_uncertainty_ms=t, rx_uncertainty_ms=t, measured=False
        )
        adapter.capabilities = replace(adapter.capabilities, timing=timing)
    if link_profiles is not None:
        adapter.capabilities = replace(adapter.capabilities, profiles=link_profiles)
    about = {"bench": bench, "bands_hz": modem.bands_hz}
    port = type("Port", (ModemPort,), {**about, "rx_late_ms": rx_late_ms, "narrow_only": narrow})
    return assemble(
        sim,
        config,
        cast(SimAdapter, adapter),
        port,
        duty_fraction=duty_fraction,
        half_store=half_store,
        radio=radio,
        max_keydown_ms=MAX_KEYDOWN_MS,
    )
