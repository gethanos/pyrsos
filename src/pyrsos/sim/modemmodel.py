# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Pyrsos-DATAC modem without its sound (T7.7; decision 0123).

``ModelAdapter`` is the real adapter with its queue, its choice of modes and its
events. Only what the sound decides is drawn from figures measured on the audio
bench instead: whether a burst arrives, alone or against others, the modem's estimate of
its ratio, and how soon a busy channel is sensed and reported clear. ``ModelBench``
stands where ``ScenarioBench`` does. Who hears what, when, how strong and on which
frequency is decided by the simulator's channel in both.

That makes many stations and thousands of runs possible. How far it can be trusted is
in the report of T7.7 (docs/reports/m7-many-stations.md).
"""

from __future__ import annotations

import random
from bisect import bisect_right
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from math import log10
from typing import Any

from pyrsos.adapters.datac import profile
from pyrsos.adapters.datac.adapter import DatacAdapter
from pyrsos.adapters.datac.codec2 import SAMPLE_RATE, Received
from pyrsos.codec.clock import Clock
from pyrsos.link_api import AdapterCapabilities, ProfileRef
from pyrsos.sim.audiobench import OUTPUT_LATENCY_MS
from pyrsos.sim.channel import Delivery
from pyrsos.sim.runner import Simulation

FIRST_ASSESSMENT_MS = 1_200  # the detector's first second, and its average
# The modes it has figures of: those of a channel that permits them all. The narrow ones
# are not among them (decision 0137).
MODES = tuple(sorted({*profile.LADDER, *profile.ROBUST_BURSTS}))
NEVER = 9_999
CLEAR_MS = 650  # and the channel as clear this long after its end
CLEAR_AFTER_OWN_MS = 250  # or after the station's own burst, unless another is there
DECODED_MS = 55  # a block is reported this long after its burst
OVERLAP_NOTICED = 0.85  # a collision is known as one this often (decision 0116)
_PER_MS = SAMPLE_RATE // 1_000


def _between(x: float, xs: Sequence[float], ys: Sequence[float]) -> float:
    """``ys`` over ``xs``, straight lines between, level outside."""
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    i = bisect_right(xs, x)
    share = (x - xs[i - 1]) / (xs[i] - xs[i - 1])
    return ys[i - 1] + share * (ys[i] - ys[i - 1])


def _filled(values: Sequence[float | None]) -> tuple[float, ...]:
    """Without gaps: where nothing was received, the nearest estimate below or above."""
    last = next(v for v in values if v is not None)
    filled = []
    for value in values:
        last = last if value is None else value
        filled.append(last)
    return tuple(filled)


@dataclass(frozen=True, slots=True)
class ModemFigures:
    """What the bench measured. ``received`` and ``estimate`` are over ``ratios_db``, for
    each mode. ``against`` is the chance of a burst that another overlaps, by (its
    mode, the other's): over ``starts_ms``, its start less the other's, a row over
    ``stronger_db``, its ratio less the other's."""

    ratios_db: tuple[float, ...]
    received: dict[int, tuple[float, ...]]
    estimate: dict[int, tuple[float, ...]]
    estimate_spread_db: float
    stronger_db: tuple[float, ...]
    starts_ms: dict[tuple[int, int], tuple[int, ...]]
    against: dict[tuple[int, int], tuple[tuple[float, ...], ...]]
    # When the busy detector noticed each burst of a mode, in ms after its start, by the
    # burst's ratio; NEVER: not before its end.
    sensed_ms: dict[int, dict[int, tuple[int, ...]]]

    @classmethod
    def of_counts(cls, counts: Mapping[str, Sequence[Any]], fading: bool) -> ModemFigures:
        """The figures from the counts of ``tools/modem_figures.py``: [bursts,
        received, mean estimate, its spread] under "alone FADING MODE RATIO", [pairs,
        first received, second received] under "overlapped FADING FIRST SECOND
        STRONGER LATER", the second burst's ratio and start less the first's, and the
        delays of ``sensed_ms`` under "sensed FADING MODE RATIO"."""
        alone: dict[int, dict[int, Sequence[Any]]] = {}
        sensed: dict[int, dict[int, tuple[int, ...]]] = {}
        pairs: dict[tuple[int, int], dict[int, dict[int, list[int]]]] = {}
        for name, count in counts.items():
            kind, fades, *key = name.split()
            if int(fades) != fading:
                continue
            if kind != "overlapped":
                mode, ratio = map(int, key)
                if kind == "alone":
                    alone.setdefault(mode, {})[ratio] = count
                else:
                    sensed.setdefault(mode, {})[ratio] = tuple(count)
                continue
            first, second, stronger, later = map(int, key)
            for modes, start, more, heard in (
                ((first, second), -later, -stronger, count[1]),
                ((second, first), later, stronger, count[2]),
            ):
                cell = pairs.setdefault(modes, {}).setdefault(start, {}).setdefault(more, [0, 0])
                cell[0] += heard
                cell[1] += count[0]
        ratios = sorted(alone[profile.ROBUST_MODE])
        spreads = [c[3] for row in alone.values() for c in row.values() if c[1] > 1]
        differences = sorted(next(iter(next(iter(pairs.values())).values())))
        return cls(
            tuple(ratios),
            {m: tuple(row[r][1] / row[r][0] for r in ratios) for m, row in alone.items()},
            {m: _filled([row[r][2] for r in ratios]) for m, row in alone.items()},
            sum(spreads) / len(spreads),
            tuple(differences),
            {modes: tuple(sorted(by_start)) for modes, by_start in pairs.items()},
            {
                modes: tuple(
                    tuple(row[d][0] / row[d][1] for d in differences)
                    for _, row in sorted(by_start.items())
                )
                for modes, by_start in pairs.items()
            },
            sensed,
        )

    def alone(self, mode: int, snr_db: float) -> float:
        return _between(snr_db, self.ratios_db, self.received[mode])

    def overlapped(self, modes: tuple[int, int], later_ms: int, stronger_db: float) -> float:
        rows = [_between(stronger_db, self.stronger_db, row) for row in self.against[modes]]
        return _between(later_ms, self.starts_ms[modes], rows)

    def sensed(self, mode: int, snr_db: float, rng: random.Random) -> int:
        """When a detector notices a burst: one of the measured delays, at the nearest
        ratio."""
        measured = self.sensed_ms[mode]
        return rng.choice(measured[min(measured, key=lambda ratio: abs(ratio - snr_db))])


def _power_sum_db(ratios_db: Sequence[float]) -> float:
    return 10 * log10(sum(10 ** (ratio / 10) for ratio in ratios_db))


@dataclass(slots=True, eq=False)
class _Arrival:
    delivery: Delivery
    mode: int
    block: bytes
    end_ms: int  # earlier than the delivery's when it was cut short
    noticed_ms: int = 0  # when the busy detector notices it


class _Modulator:
    """The "sound" of a block: its mode and its bytes."""

    def __init__(self, mode: int) -> None:
        self.mode = mode

    def modulate(self, block: bytes) -> bytes:
        return bytes([self.mode]) + block

    def close(self) -> None: ...


class ModelDevice:
    """A station's sound device, and what its receivers make of the arrivals."""

    uncertainty_ms = 1
    measured = True

    def __init__(self, bench: ModelBench, name: str, clock: Clock) -> None:
        self.bench = bench
        self.name = name
        self.clock = clock
        self.listener: ModelAdapter | None = None
        self.arrivals: list[_Arrival] = []
        self.own: list[tuple[int, int]] = []  # when it transmitted
        self.reached: list[_Arrival] = []  # what its last burst became elsewhere
        self._burst: tuple[object, int, int] | None = None  # (its mark, start, end)

    # ---------------------------------------------------------- transmitting

    def play(
        self,
        audio: bytes,
        lead_samples: int,
        started: Callable[[int], None],
        ended: Callable[[int], None],
    ) -> None:
        sim, mark, mode = self.bench.sim, object(), audio[0]
        start = sim.now_ms + OUTPUT_LATENCY_MS + lead_samples // _PER_MS
        end = start + profile.MODES[mode].burst_ms
        self._burst = (mark, start, end)
        self.own = [*self.own[-3:], (sim.now_ms, end)]
        self.reached = self.bench.carry(self.name, mode, audio[1:], start, end)

        def report(call: Callable[[int], None], over: bool) -> None:
            if self._burst is not None and self._burst[0] is mark:
                self._burst = None if over else self._burst
                call(self.clock.monotonic_ms())
                if over:
                    self._look(CLEAR_AFTER_OWN_MS)

        sim.schedule(start, lambda: report(started, False))
        sim.schedule(end, lambda: report(ended, True))

    def stop(self) -> int:
        if self._burst is None:
            return 0
        (_, start, end), self._burst = self._burst, None
        now = self.bench.sim.now_ms
        self.own[-1] = (self.own[-1][0], now)
        for arrival in self.reached:
            arrival.end_ms -= end - now
        self._look(CLEAR_AFTER_OWN_MS)
        return min(end - start, max(0, now - start)) * _PER_MS

    # ------------------------------------------------------------- receiving

    def begins(self, arrival: _Arrival) -> None:
        now = self.bench.sim.now_ms
        longest = max(m.burst_ms for m in profile.MODES.values())
        self.arrivals = [a for a in self.arrivals if a.end_ms > now - 2 * longest]
        self.arrivals.append(arrival)
        d = arrival.delivery
        after = self.bench.figures.sensed(arrival.mode, d.snr_db, self.bench.rng(d, "sensed"))
        arrival.noticed_ms = now + after
        self._look(after)
        self.bench.sim.schedule(d.end_ms, lambda: self._ends(arrival))

    def _look(self, after_ms: int) -> None:
        """The detector is asked then: a change of the channel shows by that time."""
        sim = self.bench.sim
        sim.schedule(sim.now_ms + after_ms, self._assess)

    def _assess(self) -> None:
        listener, now = self.listener, self.bench.sim.now_ms
        if listener is None or self._burst is not None or not listener.listening:
            return
        there = [a for a in self.arrivals if a.delivery.start_ms <= now and self._tuned(a)]
        there = [a for a in there if a.noticed_ms <= now or a.end_ms <= now]
        if any(now < a.end_ms for a in there):
            listener.sensed(True)
            return
        own_end = max((end for _, end in self.own), default=0)
        ends = [a.end_ms + CLEAR_MS for a in there if a.end_ms > own_end]
        if ends and max(ends) > now:
            self._look(max(ends) - now)
            return
        listener.sensed(False)

    def _tuned(self, arrival: _Arrival) -> bool:
        d = arrival.delivery
        return self.bench.sim.channel.stayed_on(self.name, d.dial_hz, d.start_ms, arrival.end_ms)

    def _ends(self, arrival: _Arrival) -> None:
        self._look(CLEAR_MS)
        d, listener = arrival.delivery, self.listener
        if listener is None or not listener.listening or not self._tuned(arrival):
            return
        if any(start < arrival.end_ms and end > d.start_ms for start, end in self.own):
            return  # deaf for a part of it
        figures, rng = self.bench.figures, self.bench.rng(d, "received")
        chance = figures.alone(arrival.mode, d.snr_db) if arrival.end_ms == d.end_ms else 0.0
        others = [a for a in self.arrivals if a is not arrival and self._overlap(a, arrival)]
        for other in others:
            # Those that sound at the same time as it add to its strength.
            at_once = [a for a in others if a is other or self._overlap(a, other)]
            chance *= figures.overlapped(
                (arrival.mode, other.mode),
                d.start_ms - other.delivery.start_ms,
                d.snr_db - _power_sum_db([a.delivery.snr_db for a in at_once]),
            )
        payload = arrival.block if rng.random() < chance else None
        known = bool(others) and rng.random() < OVERLAP_NOTICED
        estimate = _between(d.snr_db, figures.ratios_db, figures.estimate[arrival.mode])
        estimate += rng.gauss(0, figures.estimate_spread_db)
        sim = self.bench.sim
        sim.schedule(
            sim.now_ms + DECODED_MS,
            lambda: listener.received(arrival.mode, payload, estimate, known),
        )

    def _overlap(self, a: _Arrival, b: _Arrival) -> bool:
        return (
            a.delivery.dial_hz == b.delivery.dial_hz
            and (a.delivery.src, a.delivery.sent_ms) != (b.delivery.src, b.delivery.sent_ms)
            and a.delivery.start_ms < b.end_ms
            and b.delivery.start_ms < a.end_ms
        )


@dataclass(slots=True)
class ModelBench:
    """The devices of a run on the simulator's own channel."""

    sim: Simulation
    figures: ModemFigures
    devices: dict[str, ModelDevice] = field(default_factory=dict)
    sent_until: dict[str, int] = field(default_factory=dict)

    def device(self, name: str, clock: Clock) -> ModelDevice:
        self.devices[name] = ModelDevice(self, name, clock)
        return self.devices[name]

    def rng(self, delivery: Delivery, what: str) -> random.Random:
        """This arrival's own draws, whatever else happens in the run."""
        d = delivery
        return random.Random(f"{self.sim.seed}:{d.src}>{d.dst}@{d.sent_ms}:{what}")

    def carry(self, name: str, mode: int, block: bytes, start: int, end: int) -> list[_Arrival]:
        self.sent_until[name] = end
        arrivals = []
        for delivery in self.sim.channel.transmit(name, block, start, end):
            if delivery.copy:  # a radio channel does not do that
                continue
            arrival = _Arrival(delivery, mode, block, delivery.end_ms)
            arrivals.append(arrival)
            device = self.devices[delivery.dst]
            self.sim.schedule(delivery.start_ms, partial(device.begins, arrival))
        return arrivals

    def retuned(self, name: str) -> None:
        """Nothing under way counts any more: ``stayed_on`` sees to it."""


class ModelAdapter(DatacAdapter):
    """The adapter of ``ModelDevice``. It opens no library and hears no sound."""

    device: ModelDevice

    @property
    def listening(self) -> bool:
        return self._is_open

    async def open(self, profile_ref: ProfileRef) -> AdapterCapabilities:
        assert profile_ref in self.capabilities.profiles
        self._modulators = {mode: _Modulator(mode) for mode in MODES}  # type: ignore[misc]
        self._is_open, self._closed, self._busy = True, False, None
        self.device._look(FIRST_ASSESSMENT_MS)
        return self.capabilities

    def retuned(self) -> None:
        if self._is_open:
            self._busy = None
            self.device._look(FIRST_ASSESSMENT_MS)

    def sensed(self, busy: bool) -> None:
        if busy != self._busy and self._playing is None:
            self._report(busy, self.clock.monotonic_ms())

    def received(self, mode: int, payload: bytes | None, estimate_db: float, known: bool) -> None:
        if self._is_open:
            self._overlap = known
            burst = Received(payload, 0, estimate_db)
            self._burst(mode, burst, self.clock.monotonic_ms())
