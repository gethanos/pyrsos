# SPDX-License-Identifier: AGPL-3.0-or-later
"""Two session machines on a lossy link, in simulated time, for M3 tests.

The initiator A and responder B exchange frames with a fixed delay; a test
decides which frames are lost with ``cut(direction, start, end)``. The driver
does what the runtime will (T3.6): runs timers, draws backoff jitter from a
seed, tells each machine ``FrameSent`` for its own session frames, and answers
a RESUME for an unknown session at station level. A restarted responder is a
fresh machine that holds no session.
"""

from __future__ import annotations

import heapq
import random
from dataclasses import dataclass, field
from typing import Any

from pyrsos.codec import DiscoveryHeader, Frame, ProfileRef, SessionHeader
from pyrsos.codec.frames import ChannelRequest, ChannelResult
from pyrsos.codec.registry import Capability
from pyrsos.state import (
    AcceptRequest,
    CancelTimer,
    Connect,
    FrameReceived,
    FrameSent,
    Initiator,
    Notify,
    Phase,
    Responder,
    SendFrame,
    SessionState,
    StartBackoff,
    StartTimer,
    StationConfig,
    TimerFired,
    UnknownResume,
    UnknownResumeState,
)

A, B = "SV1TEU", "QD1ABC"
SIM = ProfileRef(0x8001, 1)
IM = ChannelRequest(ProfileRef(0x0001, 1), ())


def config(callsign: str) -> StationConfig:
    return StationConfig(callsign, (SIM,), Capability.DATAGRAM, 4096, 64)


@dataclass
class Pair:
    seed: int = 1
    delay_ms: int = 500
    now: int = 0
    machines: dict[str, Any] = field(default_factory=dict)
    states: dict[str, SessionState] = field(default_factory=dict)
    notes: list[tuple[int, str, Notify]] = field(default_factory=list)
    frames: list[tuple[int, str, Frame, bool]] = field(
        default_factory=list
    )  # (t, sender, frame, delivered)
    cuts: list[tuple[str, int, int]] = field(default_factory=list)
    unknown: dict[str, UnknownResumeState] = field(default_factory=dict)
    _queue: list[tuple[int, int, Any]] = field(default_factory=list)
    _seq: int = 0
    _timers: dict[tuple[str, str], int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.rng = random.Random(self.seed)
        self.machines = {A: Initiator(config(A)), B: Responder(config(B))}
        self.states = {A: SessionState(), B: SessionState()}
        self.unknown = {A: UnknownResumeState(), B: UnknownResumeState()}

    # ------------------------------------------------------------------ setup

    def connect(self, half_a: int = 0x3A7C, half_b: int = 0x51E2) -> int:
        """Runs session setup; returns the Session ID."""
        self.feed(A, Connect(B, self.rng.randint(1, 0xFFFF), half_a, (SIM,), (IM,)))
        self.half_b = half_b
        self.run_until(
            lambda: (
                self.states[A].phase is Phase.CONNECTED and self.states[B].phase is Phase.CONNECTED
            ),
            60_000,
        )
        sid = self.states[A].session_id
        assert sid is not None
        return sid

    def restart(self, station: str) -> None:
        """The station loses all session state, as after a gateway restart."""
        self.states[station] = SessionState()
        self.machines[station] = (
            Responder(config(station)) if station == B else Initiator(config(station))
        )
        for key in [k for k in self._timers if k[0] == station]:  # its timers die with it
            self._timers[key] += 1

    def cut(self, sender: str, start: int, end: int) -> None:
        """Frames sent by ``sender`` in [start, end) are lost."""
        self.cuts.append((sender, start, end))

    # ------------------------------------------------------------------- loop

    def feed(self, station: str, event: Any) -> None:
        step = self.machines[station].step(self.states[station], event, self.now)
        self.states[station] = step.state
        for action in step.actions:
            self._do(station, action)

    def run_until(self, done: Any, limit_ms: int) -> None:
        """Runs events until ``done()`` holds or ``limit_ms`` has passed."""
        end = self.now + limit_ms
        while self._queue and self._queue[0][0] <= end:
            if done is not None and done():
                return
            t, _, fn = heapq.heappop(self._queue)
            self.now = t
            fn()
        if done is None or not done():
            self.now = end

    def run_for(self, ms: int) -> None:
        self.run_until(None, ms)

    def phase(self, station: str) -> Phase:
        return self.states[station].phase

    def kinds(self, station: str) -> list[str]:
        return [n.kind for _, s, n in self.notes if s == station]

    # ---------------------------------------------------------------- actions

    def _at(self, t: int, fn: Any) -> None:
        heapq.heappush(self._queue, (t, self._seq, fn))
        self._seq += 1

    def _do(self, station: str, action: Any) -> None:
        if isinstance(action, StartTimer):
            self._arm(station, action.name, action.at_ms)
        elif isinstance(action, StartBackoff):
            self._arm(
                station,
                action.name,
                self.now + action.base_ms + self.rng.randint(0, action.jitter_ms),
            )
        elif isinstance(action, CancelTimer):
            key = (station, action.name)
            self._timers[key] = self._timers.get(key, 0) + 1
        elif isinstance(action, SendFrame):
            self._send(station, action.frame)
        elif isinstance(action, Notify):
            self.notes.append((self.now, station, action))
            if station == B and action.kind == "request":
                self._at(
                    self.now,
                    lambda: self.feed(B, AcceptRequest(self.half_b, (ChannelResult(0, ()),))),
                )

    def _arm(self, station: str, name: str, at: int) -> None:
        key = (station, name)
        generation = self._timers.get(key, 0) + 1
        self._timers[key] = generation

        def fire() -> None:
            if self._timers.get(key) == generation:
                self.feed(station, TimerFired(name, self.now))

        self._at(max(at, self.now), fire)

    def _send(self, sender: str, frame: Frame) -> None:
        lost = any(s == sender and start <= self.now < end for s, start, end in self.cuts)
        self.frames.append((self.now, sender, frame, not lost))
        if isinstance(frame.header, SessionHeader):
            self._at(self.now, lambda: self.feed(sender, FrameSent(frame)))
        if lost:
            return
        receiver = B if sender == A else A
        self._at(self.now + self.delay_ms, lambda: self._receive(receiver, frame))

    def _receive(self, station: str, frame: Frame) -> None:
        h, mine = frame.header, self.states[station].session_id
        if isinstance(h, DiscoveryHeader):  # a RESUME for no session here (spec 9.2)
            held = () if mine is None or self.phase(station) is Phase.CLOSED else (mine,)
            step = UnknownResume(station).handle(self.unknown[station], frame, self.now, held)
            self.unknown[station] = step.state
            for action in step.actions:
                self._do(station, action)
        if isinstance(h, SessionHeader) and h.session_id != mine:
            return  # spec 5.4 step 6: unknown Session ID
        self.feed(station, FrameReceived(frame))
