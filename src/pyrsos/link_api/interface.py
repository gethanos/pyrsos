# SPDX-License-Identifier: AGPL-3.0-or-later
"""Modem adapter contract (Guide 6.4, spec 3.5, 3.6, 11.6)."""

import enum
import math
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol, TypeAlias

# Adapters timestamp events on the injected gateway clock (Guide 6.4) and may
# not import the codec, so the clock protocol is re-exported here (decision 0017).
from pyrsos.codec.clock import Clock as Clock

# ProfileRef is defined with the codec, because frames carry profiles (decision 0009).
from pyrsos.codec.interface import ProfileRef as ProfileRef


class JobState(enum.Enum):
    ACCEPTED = "accepted"
    QUEUED = "queued"
    PTT_ON = "ptt_on"
    TX_STARTED = "tx_started"
    TX_COMPLETED = "tx_completed"
    LINK_ACKED = "link_acked"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"  # terminal


class Health(enum.Enum):
    READY = "ready"
    BUSY = "busy"
    DEGRADED = "degraded"
    RESTARTING = "restarting"
    FAILED = "failed"


class ErrorCategory(enum.Enum):
    CONFIG = "config"
    DEVICE = "device"
    MODEM = "modem"
    TIMEOUT = "timeout"
    INTERNAL = "internal"


@dataclass(frozen=True, slots=True)
class TimingDecl:
    tx_event: str  # e.g. "waveform_end"
    rx_event: str  # e.g. "frame_decoded"
    tx_uncertainty_ms: int
    rx_uncertainty_ms: int
    measured: bool

    def meets(self, relative_bound_ms: int) -> bool:
        """Whether this adapter's side of the relative uncertainty fits: TX and RX
        each at most half the bound, so two adapters that both fit stay within it
        together (spec 3.6; decision 0101 point 2)."""
        half = relative_bound_ms / 2
        return self.tx_uncertainty_ms <= half and self.rx_uncertainty_ms <= half


MIN_MTU = 64  # spec 11: the smallest session MTU a link profile may declare
LINK_ARQ = frozenset({"native", "profile", "none"})


@dataclass(frozen=True, slots=True)
class AdapterCapabilities:
    api_version: int
    profiles: tuple[ProfileRef, ...]
    mtu: int
    discovery_max: int
    modes: tuple[int, ...]
    robust_mode: int
    link_arq: str  # "native" | "profile" | "none"
    soft_combining: bool
    max_queue: int
    timing: TimingDecl
    frames_per_burst: int = 1  # most Pyrsos frames one burst carries (spec 11.1)
    # A busy detector that reports every change (spec 3.5 item 6). False: none, and
    # the transport treats the channel as unknown and relies on listening and
    # backoff alone (spec 6.2; decision 0078).
    channel_sensing: bool = True
    ack_initial_ms: int = 6_000  # initial record ACK timeout of the link profile (spec A.4)
    # The longest a burst in the robust mode keeps the radio transmitting: the QSY
    # transition delay has to cover its repeats (spec 12.3).
    robust_burst_ms: int = 2_500
    # The longest frame a new record is cut into, where the link carries shorter ones than
    # the MTU better (decision 0137); None: the MTU.
    fragment_max: int | None = None

    def __post_init__(self) -> None:
        """A declaration that cannot be true is refused before anything relies on
        it (spec 3.5, 11; decision 0078)."""
        problems = []
        if self.api_version < 1:
            problems.append(f"API version {self.api_version}")
        if not self.profiles:
            problems.append("no link profile")
        if self.mtu < MIN_MTU:
            problems.append(f"MTU {self.mtu} below the minimum {MIN_MTU}")
        if self.discovery_max < MIN_MTU:
            problems.append(f"discovery maximum {self.discovery_max} below {MIN_MTU}")
        if not self.modes or len(set(self.modes)) != len(self.modes):
            problems.append("no modes, or a mode listed twice")
        if self.robust_mode not in self.modes:
            problems.append(f"robust mode {self.robust_mode} not among the modes")
        if self.link_arq not in LINK_ARQ:
            problems.append(f"link ARQ {self.link_arq!r}")
        if self.max_queue < 1:
            problems.append(f"queue of {self.max_queue}")
        if self.timing.tx_uncertainty_ms < 0 or self.timing.rx_uncertainty_ms < 0:
            problems.append("negative timing uncertainty")
        if not 3_000 <= self.ack_initial_ms <= 60_000:  # the bounds of spec A.4
            problems.append(f"initial ACK timeout {self.ack_initial_ms} ms not 3 to 60 s")
        if self.fragment_max is not None and not MIN_MTU <= self.fragment_max <= self.mtu:
            problems.append(f"fragments of {self.fragment_max} bytes, not {MIN_MTU} to the MTU")
        if self.robust_burst_ms < 1:
            problems.append(f"robust burst of {self.robust_burst_ms} ms")
        if not 1 <= self.frames_per_burst <= 255:
            problems.append(f"frames per burst {self.frames_per_burst} not 1 to 255")
        if problems:
            raise ValueError("adapter capabilities: " + "; ".join(problems))


@dataclass(frozen=True, slots=True)
class TxJob:
    frames: tuple[bytes, ...]  # whole Pyrsos frames for one burst
    robust: bool
    pollable_last: bool  # last frame carries POLL


@dataclass(frozen=True, slots=True)
class JobEvent:
    job_id: int
    state: JobState
    at_ms: int  # adapter monotonic timestamp
    error: ErrorCategory | None = None
    bytes_on_air: bool | None = None  # for CANCELLED


@dataclass(frozen=True, slots=True)
class RxFrame:
    data: bytes  # exactly one Pyrsos frame
    mode: int
    at_ms: int  # RX completion
    snr_db: float | None


@dataclass(frozen=True, slots=True)
class LinkFrame:
    """What a link profile with rate control has to know of a frame, and no more
    (decision 0116). The station tells it, so that no adapter reads frames."""

    session_id: int  # an open session of this station
    data: bool  # a record or datagram frame, which may leave the robust mode
    polls: bool
    restart: bool = False  # the session lost its link: back to the robust mode


@dataclass(frozen=True, slots=True)
class RxFailure:
    mode: int | None
    at_ms: int


# What a DEGRADED adapter may name as reduced (spec 3.5 item 6, decision 0071).
DEGRADABLE = frozenset({"snr_reporting", "busy_detection", "rate_control", "timing_accuracy"})


@dataclass(frozen=True, slots=True)
class HealthEvent:
    health: Health
    error: ErrorCategory | None = None
    # DEGRADED: which capabilities are reduced, each from DEGRADABLE. The adapter
    # still transmits and receives valid bursts; one that cannot reports FAILED.
    degraded: tuple[str, ...] = ()
    # BUSY and READY: when the channel assessment was made, in the adapter's clock
    # domain (spec 3.5 item 6, 3.6). Required: an assessment without a time cannot
    # be told from a late one (decision 0078).
    at_ms: int | None = None

    def __post_init__(self) -> None:
        if self.health in (Health.BUSY, Health.READY) and self.at_ms is None:
            raise ValueError(f"a {self.health.value} assessment needs its time")
        unknown = set(self.degraded) - DEGRADABLE
        if unknown:
            raise ValueError(f"unknown degraded capabilities: {sorted(unknown)}")
        if self.degraded and self.health is not Health.DEGRADED:
            raise ValueError("only a DEGRADED event names reduced capabilities")


@dataclass(frozen=True, slots=True)
class Metrics:
    """What an adapter reports about the link (spec 11.6), each field where
    available. ``at_ms`` is when it was measured, in the adapter's clock, from
    which its age is known (decision 0081)."""

    at_ms: int
    snr_db: float | None = None
    decode_ok: int = 0
    decode_fail: int = 0
    mode: int | None = None
    goodput_bps: float | None = None
    quality: str | None = None  # "good" | "fair" | "poor" | "very_poor" | "lost"
    measured: bool = True
    bandwidth_hz: int | None = None  # of the current mode
    frame_error_rate: float | None = None  # estimated, 0 to 1
    link_retransmissions: int | None = None  # by the modem's own link ARQ

    def __post_init__(self) -> None:
        """A report that cannot be true is refused where the adapter makes it, as
        HealthEvent and AdapterCapabilities are, not later where it is used
        (decision 0083)."""
        problems = []
        measured = (self.snr_db, self.goodput_bps, self.frame_error_rate)
        if any(v is not None and not math.isfinite(v) for v in measured):
            problems.append("a value that is not a finite number")
        if self.quality is not None and self.quality not in QUALITIES:
            problems.append(f"quality {self.quality!r}")
        if self.frame_error_rate is not None and not 0 <= self.frame_error_rate <= 1:
            problems.append(f"frame error rate {self.frame_error_rate}")
        counts = (self.decode_ok, self.decode_fail, self.link_retransmissions or 0)
        if min(counts) < 0:
            problems.append("a negative count")
        if self.bandwidth_hz is not None and self.bandwidth_hz <= 0:
            problems.append(f"bandwidth {self.bandwidth_hz} Hz")
        if self.goodput_bps is not None and self.goodput_bps < 0:
            problems.append(f"goodput {self.goodput_bps}")
        if problems:
            raise ValueError("adapter metrics: " + "; ".join(problems))


# The link-quality classes of spec 11.6, as an adapter reports them.
QUALITIES = frozenset({"good", "fair", "poor", "very_poor", "lost"})


AdapterEvent: TypeAlias = JobEvent | RxFrame | RxFailure | HealthEvent | Metrics


class QueueFull(Exception):
    """Raised by submit() when the queue is at max_queue (backpressure)."""


class ModemAdapter(Protocol):
    async def open(self, profile: ProfileRef) -> AdapterCapabilities: ...
    async def close(self) -> None: ...
    async def submit(self, job: TxJob) -> int:
        """Returns a job ID; raises QueueFull. Never keys PTT itself: the burst is
        released only under a TxGrant from the transmit controller."""

    async def cancel(self, job_id: int) -> None: ...
    def fits(self, job: TxJob) -> bool:
        """Whether one burst can carry the job's frames, in the mode it would go in
        now (spec 11.1; decision 0115)."""

    def queue_depth(self) -> int: ...
    def events(self) -> AsyncIterator[AdapterEvent]: ...
