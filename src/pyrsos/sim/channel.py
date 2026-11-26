# SPDX-License-Identifier: AGPL-3.0-or-later
"""Channel models for the simulator (spec 14.2, Guide 7.2; T2.4).

A ``Channel`` carries bursts between named stations. Each direction of each
station pair is a path with its own ``PathModel``, so paths can be asymmetric.
Per burst a path applies, in order: Gilbert-Elliott burst loss, independent
loss, delay with jitter, reordering and duplication. Half-duplex deafness is
checked when a burst arrives: a station that was transmitting at any time
during the arrival hears nothing.

Randomness comes only from the seed: every path draws from its own
``random.Random`` derived from the channel seed and the path's endpoints, so
adding a station or a path never changes what another path does, and the
same seed always gives the same deliveries.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field, replace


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

    def __post_init__(self) -> None:
        for name in ("loss", "reorder", "duplicate"):
            _probability(name, getattr(self, name))
        for name in ("delay_ms", "jitter_ms", "reorder_ms", "duplicate_ms"):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} must not be negative")


PERFECT = PathModel()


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


@dataclass(slots=True)
class _Fading:
    bad: bool
    until_ms: float


@dataclass(slots=True)
class _Path:
    model: PathModel
    rng: random.Random
    fading: _Fading | None = None

    def bad_at(self, t_ms: int) -> bool:
        ge = self.model.fading
        assert ge is not None
        if self.fading is None:  # start in the stationary distribution
            bad = self.rng.random() < ge.fraction_bad
            self.fading = _Fading(bad, t_ms + self._stay(bad))
        while t_ms >= self.fading.until_ms:
            self.fading.bad = not self.fading.bad
            self.fading.until_ms += self._stay(self.fading.bad)
        return self.fading.bad

    def _stay(self, bad: bool) -> float:
        ge = self.model.fading
        assert ge is not None
        mean = ge.mean_bad_ms if bad else ge.mean_good_ms
        return self.rng.expovariate(1.0 / mean)


@dataclass(slots=True)
class Channel:
    """Paths between stations, and every transmission for half-duplex checks."""

    seed: int
    default: PathModel = PERFECT
    _models: dict[tuple[str, str], PathModel] = field(default_factory=dict)
    _paths: dict[tuple[str, str], _Path] = field(default_factory=dict)
    _stations: list[str] = field(default_factory=list)
    _tx: dict[str, list[tuple[int, int]]] = field(default_factory=dict)
    _last_ms: dict[tuple[str, str], int] = field(default_factory=dict)

    def attach(self, station: str) -> None:
        if station in self._stations:
            raise ValueError(f"station {station} already attached")
        self._stations.append(station)
        self._tx[station] = []

    def set_path(self, src: str, dst: str, model: PathModel) -> None:
        """The model for bursts from ``src`` to ``dst`` only."""
        if (src, dst) in self._paths:
            raise ValueError(f"path {src}>{dst} already in use")
        self._models[(src, dst)] = model

    def set_link(self, a: str, b: str, model: PathModel) -> None:
        """The same model in both directions (two independent paths)."""
        self.set_path(a, b, model)
        self.set_path(b, a, model)

    def transmit(self, src: str, burst: bytes, start_ms: int, end_ms: int) -> list[Delivery]:
        """Sends ``burst`` from ``src`` during [start_ms, end_ms]; returns what
        arrives where, unordered. Each path's transmissions must not go back in time."""
        if src not in self._tx:
            raise ValueError(f"unknown station {src}")
        if end_ms < start_ms:
            raise ValueError("a transmission cannot end before it starts")
        self._tx[src].append((start_ms, end_ms))
        out: list[Delivery] = []
        for dst in self._stations:
            if dst != src:
                out += self._through(src, dst, burst, start_ms, end_ms)
        return out

    def heard(self, delivery: Delivery) -> bool:
        """False when the receiver transmitted at any time during the arrival
        (half-duplex deafness). Call it once the arrival has ended."""
        for start, end in self._tx[delivery.dst]:
            if start <= delivery.end_ms and end >= delivery.start_ms:
                return False
        return True

    def forget_before(self, t_ms: int) -> None:
        """Drops transmissions that ended before ``t_ms``; bounds memory in long runs."""
        for station, spans in self._tx.items():
            self._tx[station] = [(start, end) for start, end in spans if end >= t_ms]

    # ------------------------------------------------------------------ paths

    def _path(self, src: str, dst: str) -> _Path:
        path = self._paths.get((src, dst))
        if path is None:
            model = self._models.get((src, dst), self.default)
            path = _Path(model, random.Random(f"{self.seed}:{src}>{dst}"))
            self._paths[(src, dst)] = path
        return path

    def _through(self, src: str, dst: str, burst: bytes, start: int, end: int) -> list[Delivery]:
        key = (src, dst)
        if start < self._last_ms.get(key, start):
            raise ValueError(f"path {src}>{dst} went back in time")
        self._last_ms[key] = start
        path = self._path(src, dst)
        m, rng = path.model, path.rng
        if m.fading is not None:
            loss_now = m.fading.loss_bad if path.bad_at(start) else m.fading.loss_good
            if rng.random() < loss_now:
                return []
        if rng.random() < m.loss:
            return []
        delay = m.delay_ms + rng.randint(0, m.jitter_ms)
        if rng.random() < m.reorder:
            delay += m.reorder_ms
        snr = m.snr_db
        if m.snr_spread_db:  # drawn only when spread, so other paths' streams stay as they were
            snr += rng.uniform(-m.snr_spread_db, m.snr_spread_db)
        first = Delivery(src, dst, burst, start + delay, end + delay, start, snr_db=snr)
        if rng.random() >= m.duplicate:
            return [first]
        extra = rng.randint(0, m.duplicate_ms)
        copy = replace(
            first, start_ms=first.start_ms + extra, end_ms=first.end_ms + extra, copy=True
        )
        return [first, copy]
