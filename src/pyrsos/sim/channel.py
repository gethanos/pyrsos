# SPDX-License-Identifier: AGPL-3.0-or-later
"""Channel models for the simulator (spec 14.2, Guide 7.2; T2.4, T6.1).

A ``Channel`` carries bursts between named stations. Each direction of each
station pair is a path with its own ``PathModel``, so paths can be asymmetric,
and a path can be declared not audible, which makes hidden terminals. Per
burst a path applies, in order: Gilbert-Elliott burst loss, independent loss,
delay with jitter, reordering and duplication (decision 0020).

Every station is on a dial frequency and can retune, settling for a while
(decision 0099); a burst is on its sender's frequency. What a receiver makes
of an arrival is decided when it ends (decisions 0097 to 0099): nothing unless
it stayed on the burst's frequency throughout; nothing if it was transmitting
during it (half-duplex deafness); otherwise an arrival that overlaps arrivals
on its frequency from other transmissions survives only if its
signal-to-noise ratio beats each of theirs by the capture margin.

A path's conditions do not depend on the traffic sent through it: its fading
timeline has its own random stream and depends only on time, and each burst's
own effects are drawn from a generator keyed by the seed, the path and the
burst's send time. The same seed always gives the same deliveries, and runs
compared on one seed differ only in what the stations send.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field, replace
from enum import Enum


def _probability(name: str, value: float) -> None:
    if not 0.0 <= value <= 1.0:
        raise ValueError(f"{name} {value} is not a probability")


@dataclass(frozen=True, slots=True)
class GilbertElliott:
    """Two-state fading (spec 14.2) in continuous time.

    The path stays good and bad for exponentially distributed times with the
    given means, so fades last seconds to minutes whatever the traffic rate
    (Guide 4, QSB). A burst takes the state at its start time and is lost with
    that state's loss probability.
    """

    mean_good_ms: float
    mean_bad_ms: float
    loss_good: float = 0.0
    loss_bad: float = 1.0

    def __post_init__(self) -> None:
        if self.mean_good_ms <= 0 or self.mean_bad_ms <= 0:
            raise ValueError("Gilbert-Elliott mean durations must be positive")
        _probability("loss_good", self.loss_good)
        _probability("loss_bad", self.loss_bad)

    @property
    def fraction_bad(self) -> float:
        """Long-run share of time in the bad state."""
        return self.mean_bad_ms / (self.mean_good_ms + self.mean_bad_ms)

    @property
    def mean_loss(self) -> float:
        """Long-run loss probability of a burst sent at a random time."""
        return self.fraction_bad * self.loss_bad + (1 - self.fraction_bad) * self.loss_good


@dataclass(frozen=True, slots=True)
class PathModel:
    """What one direction of a station pair does to a burst."""

    loss: float = 0.0  # independent loss per burst
    fading: GilbertElliott | None = None  # burst loss in time
    delay_ms: int = 0  # fixed propagation and processing delay
    jitter_ms: int = 0  # extra delay, uniform 0 to jitter_ms
    reorder: float = 0.0  # chance a burst is held back
    reorder_ms: int = 0  # extra delay of a held-back burst
    duplicate: float = 0.0  # chance a burst arrives twice
    duplicate_ms: int = 0  # extra delay of the copy, uniform 0 to duplicate_ms
    snr_db: float = 15.0  # signal-to-noise ratio of what arrives (decision 0045)
    snr_spread_db: float = 0.0  # per burst, uniform within +/- this
    audible: bool = True  # False: nothing sent on this path arrives (decision 0097)

    def __post_init__(self) -> None:
        for name in ("loss", "reorder", "duplicate"):
            _probability(name, getattr(self, name))
        for name in ("delay_ms", "jitter_ms", "reorder_ms", "duplicate_ms"):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} must not be negative")


PERFECT = PathModel()
DISCOVERY_HZ = 7_100_000  # where stations start: a simulation value (decision 0099)


@dataclass(frozen=True, slots=True)
class Delivery:
    """A burst arriving at ``dst`` during [start_ms, end_ms]."""

    src: str
    dst: str
    burst: bytes
    start_ms: int
    end_ms: int
    sent_ms: int  # start of the transmission it came from
    copy: bool = False  # the duplicate, not the original
    snr_db: float = 15.0  # as the receiver measures it
    dial_hz: int = DISCOVERY_HZ  # the sender's dial when it sent the burst


@dataclass(slots=True)
class _Fading:
    """One path's Gilbert-Elliott timeline from time 0, drawn from its own stream,
    so the state at a given time does not depend on when it is asked."""

    model: GilbertElliott
    rng: random.Random
    bad: bool = False
    until_ms: float = 0.0
    started: bool = False

    def bad_at(self, t_ms: int) -> bool:
        if not self.started:  # starts at time 0 in the stationary distribution
            self.started = True
            self.bad = self.rng.random() < self.model.fraction_bad
            self.until_ms = self._stay(self.bad)
        while t_ms >= self.until_ms:
            self.bad = not self.bad
            self.until_ms += self._stay(self.bad)
        return self.bad

    def _stay(self, bad: bool) -> float:
        mean = self.model.mean_bad_ms if bad else self.model.mean_good_ms
        return self.rng.expovariate(1.0 / mean)


class Fate(Enum):
    """What a receiver made of an arrival (decisions 0021, 0097)."""

    HEARD = "rx"
    OFF_FREQUENCY = "off"  # the receiver was not on its frequency throughout
    DEAF = "deaf"  # the receiver transmitted during it
    COLLIDED = "collided"  # lost to overlapping arrivals


@dataclass(frozen=True, slots=True)
class Reception:
    fate: Fate
    lost_to: tuple[str, ...] = ()  # senders of the overlapping arrivals it did not beat


@dataclass(slots=True)
class Channel:
    """Paths between stations, and every transmission and arrival, for deciding
    what each receiver hears."""

    seed: int
    default: PathModel = PERFECT
    capture_margin_db: float = 6.0  # a simulation choice, not a modem figure (decision 0097)
    discovery_hz: int = DISCOVERY_HZ
    _models: dict[tuple[str, str], PathModel] = field(default_factory=dict)
    _fading: dict[tuple[str, str], _Fading] = field(default_factory=dict)
    _stations: list[str] = field(default_factory=list)
    _tx: dict[str, list[tuple[int, int]]] = field(default_factory=dict)
    _arrivals: dict[str, list[Delivery]] = field(default_factory=dict)
    _last_ms: dict[tuple[str, str], int] = field(default_factory=dict)
    # Per station, each tuning in order: (from, settled, dial) in ms and Hz.
    _tuning: dict[str, list[tuple[int, int, int]]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.capture_margin_db < 0:
            raise ValueError("the capture margin must not be negative")

    def attach(self, station: str) -> None:
        if station in self._stations:
            raise ValueError(f"station {station} already attached")
        self._stations.append(station)
        self._tx[station] = []
        self._arrivals[station] = []
        self._tuning[station] = [(0, 0, self.discovery_hz)]

    def tune(self, station: str, dial_hz: int, at_ms: int, settle_ms: int) -> None:
        """Moves ``station`` to ``dial_hz`` at ``at_ms``; it is on no frequency until
        ``settle_ms`` later (decision 0099)."""
        tuning = self._tuning.get(station)
        if tuning is None:
            raise ValueError(f"unknown station {station}")
        if dial_hz <= 0 or settle_ms < 0:
            raise ValueError(f"dial {dial_hz} Hz or settle time {settle_ms} ms out of range")
        if at_ms < tuning[-1][0]:
            raise ValueError(f"{station} retunes at {at_ms} ms, before its last retune")
        if any(start <= at_ms <= end for start, end in self._tx[station]):
            raise ValueError(f"{station} retunes during its own transmission at {at_ms} ms")
        tuning.append((at_ms, at_ms + settle_ms, dial_hz))

    def dial_at(self, station: str, t_ms: int) -> int | None:
        """The station's dial at ``t_ms``; None while it settles after a retune."""
        _, settled, dial = next(e for e in reversed(self._tuning[station]) if e[0] <= t_ms)
        return dial if t_ms >= settled else None

    def set_path(self, src: str, dst: str, model: PathModel) -> None:
        """The model for bursts from ``src`` to ``dst`` only."""
        if (src, dst) in self._last_ms:
            raise ValueError(f"path {src}>{dst} already in use")
        self._models[(src, dst)] = model

    def set_link(self, a: str, b: str, model: PathModel) -> None:
        """The same model in both directions (two independent paths)."""
        self.set_path(a, b, model)
        self.set_path(b, a, model)

    def transmit(self, src: str, burst: bytes, start_ms: int, end_ms: int) -> list[Delivery]:
        """Sends ``burst`` from ``src`` during [start_ms, end_ms]; returns what
        arrives where, unordered. A path's bursts must be sent in time order, one
        per send time (decision 0097)."""
        if src not in self._tx:
            raise ValueError(f"unknown station {src}")
        if end_ms < start_ms:
            raise ValueError("a transmission cannot end before it starts")
        dial = self.dial_at(src, start_ms)
        if dial is None:
            raise ValueError(f"{src} transmits at {start_ms} ms while it settles after a retune")
        self._tx[src].append((start_ms, end_ms))
        out: list[Delivery] = []
        for dst in self._stations:
            if dst != src:
                out += self._through(src, dst, burst, start_ms, end_ms, dial)
        for delivery in out:
            self._arrivals[delivery.dst].append(delivery)
        return out

    def reception(self, delivery: Delivery) -> Reception:
        """What the receiver makes of ``delivery``; call it once the arrival has
        ended. Nothing unless the receiver was on the burst's frequency, settled,
        from the arrival's start to its end. Then deafness: a receiver that
        transmitted at any time during the arrival hears nothing. Otherwise the
        arrival survives the arrivals on its frequency from other transmissions
        that overlap it, interiors only, only if its signal-to-noise ratio beats
        each of theirs by the capture margin (decisions 0097 to 0099)."""
        if not self._stayed_on(delivery.dst, delivery.dial_hz, delivery.start_ms, delivery.end_ms):
            return Reception(Fate.OFF_FREQUENCY)
        for start, end in self._tx[delivery.dst]:
            if start <= delivery.end_ms and end >= delivery.start_ms:
                return Reception(Fate.DEAF)
        beaten: list[str] = []
        for other in self._arrivals[delivery.dst]:
            if (other.src, other.sent_ms) == (delivery.src, delivery.sent_ms):
                continue  # the same transmission: the burst itself, or its copy
            if other.dial_hz != delivery.dial_hz:
                continue
            overlaps = other.start_ms < delivery.end_ms and delivery.start_ms < other.end_ms
            if overlaps and delivery.snr_db - other.snr_db < self.capture_margin_db:
                beaten.append(other.src)
        if beaten:
            return Reception(Fate.COLLIDED, tuple(sorted(set(beaten))))
        return Reception(Fate.HEARD)

    def forget_before(self, t_ms: int) -> None:
        """Drops transmissions and arrivals that ended before ``t_ms``; bounds
        memory in long runs."""
        for station, spans in self._tx.items():
            self._tx[station] = [(start, end) for start, end in spans if end >= t_ms]
        for station, arrivals in self._arrivals.items():
            self._arrivals[station] = [d for d in arrivals if d.end_ms >= t_ms]

    def _stayed_on(self, station: str, dial_hz: int, start_ms: int, end_ms: int) -> bool:
        """On ``dial_hz``, settled, from ``start_ms`` to ``end_ms``, no retune between."""
        if self.dial_at(station, start_ms) != dial_hz:
            return False
        return not any(start_ms < at <= end_ms for at, _, _ in self._tuning[station])

    # ------------------------------------------------------------------ paths

    def _through(
        self, src: str, dst: str, burst: bytes, start: int, end: int, dial_hz: int
    ) -> list[Delivery]:
        key = (src, dst)
        last = self._last_ms.get(key)
        if last is not None and start <= last:
            raise ValueError(
                f"path {src}>{dst}: a burst at {start} ms, not after the last at {last} ms"
                " (back in time, or the same send time)"
            )
        self._last_ms[key] = start
        m = self._models.get(key, self.default)
        if not m.audible:
            return []
        rng = random.Random(f"{self.seed}:{src}>{dst}@{start}")  # this burst's own effects
        if m.fading is not None:
            fading = self._fading.get(key)
            if fading is None:
                fading = _Fading(m.fading, random.Random(f"{self.seed}:{src}>{dst}:fading"))
                self._fading[key] = fading
            loss_now = m.fading.loss_bad if fading.bad_at(start) else m.fading.loss_good
            if rng.random() < loss_now:
                return []
        if rng.random() < m.loss:
            return []
        delay = m.delay_ms + rng.randint(0, m.jitter_ms)
        if rng.random() < m.reorder:
            delay += m.reorder_ms
        snr = m.snr_db
        if m.snr_spread_db:
            snr += rng.uniform(-m.snr_spread_db, m.snr_spread_db)
        first = Delivery(
            src, dst, burst, start + delay, end + delay, start, snr_db=snr, dial_hz=dial_hz
        )
        if rng.random() >= m.duplicate:
            return [first]
        extra = rng.randint(0, m.duplicate_ms)
        copy = replace(
            first, start_ms=first.start_ms + extra, end_ms=first.end_ms + extra, copy=True
        )
        return [first, copy]
