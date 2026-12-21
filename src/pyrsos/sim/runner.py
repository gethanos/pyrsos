# SPDX-License-Identifier: AGPL-3.0-or-later
"""Discrete-event runner (spec 14.2, Guide 7.2; T2.5).

``Simulation`` owns true time and a queue of timed actions. Nothing runs on
its own: ``run`` takes the earliest action, sets true time to its due time
and calls it, until the queue is empty or a time limit is reached. Actions
due at the same time run in the order they were scheduled, so a run depends
only on its inputs and its seed.

Randomness comes from the seed only: the channel keys each path's fading and
each burst's effects to the seed (decision 0097), and ``rng(name)`` gives any
other component its own named stream.
"""

from __future__ import annotations

import heapq
import random
from collections.abc import Callable

from pyrsos.adapters.sim import profile as sim_profile
from pyrsos.sim.capture import Capture
from pyrsos.sim.channel import PERFECT, Channel, PathModel
from pyrsos.sim.clock import StationClock
from pyrsos.sim.station import SimAdapter

# A reception is judged when the arrival ends, against what overlapped it, so
# nothing that ended longer ago than the longest burst can matter again. The
# longest Pyrsos-SIM burst, eight 256-byte frames in the robust mode, takes
# about 56 s; the channel forgets what ended over twice that ago (decision 0105).
FORGET_AFTER_MS = 120_000
FORGET_EVERY_MS = 60_000


class Simulation:
    def __init__(self, seed: int, default_path: PathModel = PERFECT) -> None:
        self.seed = seed
        self.channel = Channel(seed, default_path)
        self.capture = Capture({"seed": seed, "profile": f"{sim_profile.PROFILE.profile_id:04x}/1"})
        self.stations: dict[str, SimAdapter] = {}
        self._now = 0
        self._queue: list[tuple[int, int, Callable[[], None]]] = []
        self._seq = 0
        self.forgetting = True  # a test may turn it off to compare
        self._forgot_at = 0

    @property
    def now_ms(self) -> int:
        return self._now

    def rng(self, name: str) -> random.Random:
        """A random stream of its own for ``name``, derived from the seed."""
        return random.Random(f"{self.seed}:rng:{name}")

    def schedule(self, at_ms: int, action: Callable[[], None]) -> None:
        if at_ms < self._now:
            raise ValueError(f"cannot schedule at {at_ms} ms, before now ({self._now} ms)")
        heapq.heappush(self._queue, (at_ms, self._seq, action))
        self._seq += 1

    def add_station(
        self,
        name: str,
        *,
        offset_ms: int = 0,
        drift_ppm: int = 0,
        utc_base_s: int | None = None,
        data_mode: int = sim_profile.ROBUST_MODE,
        max_queue: int = 8,
        rate_control: bool = False,
        settle_ms: int = 500,
        timing_uncertainty_ms: int = sim_profile.TIMING_UNCERTAINTY_MS,
        rx_late_ms: int = 0,
    ) -> SimAdapter:
        """A station with its own clock and a Pyrsos-SIM adapter on the channel.
        ``timing_uncertainty_ms`` is what the adapter declares (spec 3.6);
        ``rx_late_ms`` a timing error it does not declare: every decoded frame is
        reported that much after its RX completion (Q04)."""
        if name in self.stations:
            raise ValueError(f"station {name} already exists")
        clock = StationClock(self, offset_ms, drift_ppm, utc_base_s)
        self.channel.attach(name)
        caps = sim_profile.capabilities(
            max_queue=max_queue, timing_uncertainty_ms=timing_uncertainty_ms
        )
        adapter = SimAdapter(self, name, clock, caps, data_mode, settle_ms)
        adapter.rate_control = rate_control
        adapter.rx_late_ms = rx_late_ms
        self.stations[name] = adapter
        return adapter

    def run(self, until_ms: int | None = None) -> int:
        """Runs due actions in order; returns how many ran. With ``until_ms``,
        stops before later actions and leaves true time at ``until_ms``. Once a
        minute of true time it lets the channel forget what can no longer matter
        (``FORGET_AFTER_MS``), so a long run's memory stays bounded."""
        count = 0
        while self._queue and (until_ms is None or self._queue[0][0] <= until_ms):
            at, _, action = heapq.heappop(self._queue)
            self._now = at
            action()
            count += 1
            if self.forgetting and at - self._forgot_at >= FORGET_EVERY_MS:
                self.channel.forget_before(at - FORGET_AFTER_MS)
                self._forgot_at = at
        if until_ms is not None and until_ms > self._now:
            self._now = until_ms
        return count

    def pending(self) -> int:
        return len(self._queue)
