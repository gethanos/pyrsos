# SPDX-License-Identifier: AGPL-3.0-or-later
"""A minimal runner for one pure machine on a simulated station, for tests.

It executes the actions of Guide 6.3 the way the transport runtime will
(T3.6): timers on the simulation, ``StartBackoff`` delays from a seeded
stream, and ``SendFrame`` stamped with the next discovery sequence number
and handed to the station's adapter. It exists so M3 tests can run machines
in simulated time before the runtime does.
"""

from __future__ import annotations

import asyncio
import dataclasses
from typing import Any

from pyrsos.codec import Beacon, DiscoveryHeader, Frame, encode_frame
from pyrsos.link_api import TxJob
from pyrsos.sim import SimAdapter, Simulation
from pyrsos.state import (
    CancelTimer,
    Event,
    FrameSent,
    Notify,
    SendFrame,
    StartBackoff,
    StartTimer,
    TimerFired,
)


class Host:
    def __init__(
        self, sim: Simulation, adapter: SimAdapter, machine: Any, state: Any, first_sequence: int
    ) -> None:
        self.sim, self.adapter, self.machine, self.state = sim, adapter, machine, state
        self.sequence = first_sequence  # discovery space (spec 4.4)
        self.rng = sim.rng(f"host:{adapter.name}:{first_sequence}")
        self.sent: list[tuple[int, Frame]] = []  # (true time, frame)
        self.notes: list[tuple[int, Notify]] = []
        self._timers: dict[str, int] = {}  # name -> generation, so a cancelled timer never fires
        self.running = True

    def feed(self, event: Event) -> None:
        if not self.running:
            return
        step = self.machine.step(self.state, event, self.adapter.clock.monotonic_ms())
        self.state = step.state
        for action in step.actions:
            self._do(action)

    def stop(self) -> None:
        """The station goes down: no more timers or frames from this host."""
        self.running = False

    def _do(self, action: Any) -> None:
        now = self.adapter.clock.monotonic_ms()
        if isinstance(action, StartTimer):
            self._arm(action.name, max(0, action.at_ms - now))
        elif isinstance(action, StartBackoff):
            self._arm(action.name, action.base_ms + self.rng.randint(0, action.jitter_ms))
        elif isinstance(action, CancelTimer):
            self._timers[action.name] = self._timers.get(action.name, 0) + 1
        elif isinstance(action, SendFrame):
            self._send(action.frame)
        elif isinstance(action, Notify):
            self.notes.append((self.sim.now_ms, action))

    def _arm(self, name: str, delay_ms: int) -> None:
        generation = self._timers.get(name, 0) + 1
        self._timers[name] = generation

        def fire() -> None:
            if self.running and self._timers.get(name) == generation:
                self.feed(TimerFired(name, self.adapter.clock.monotonic_ms()))

        self.sim.schedule(self.sim.now_ms + delay_ms, fire)

    def _send(self, frame: Frame) -> None:
        header = frame.header
        if isinstance(header, DiscoveryHeader):
            header = dataclasses.replace(header, sequence=self.sequence)
            self.sequence = (self.sequence + 1) & 0xFFFF
        stamped = Frame(header, frame.body)
        self.sent.append((self.sim.now_ms, stamped))
        asyncio.run(
            self.adapter.submit(TxJob((encode_frame(stamped),), robust=True, pollable_last=False))
        )
        if isinstance(frame.body, Beacon):
            self.feed(FrameSent(stamped))
