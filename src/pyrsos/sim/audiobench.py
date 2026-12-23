# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sound devices on the audio channel, in the simulator's time (T7.4).

``AudioBench`` puts the audio channel of decision 0111 under the simulator's
clock: every 50 ms each device hands its adapter what it heard, and what an
adapter plays goes on the air after the device's own latency. It needs NumPy (the
``modem`` extra).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

from pyrsos.codec.clock import Clock
from pyrsos.sim.audio import SAMPLE_RATE, AudioChannel
from pyrsos.sim.runner import Simulation

PIECE_MS = 50
OUTPUT_LATENCY_MS = 20
FORGET_AFTER_MS = 30_000  # longer than any burst and any path
_PER_MS = SAMPLE_RATE // 1_000


class Listener(Protocol):
    """What a device gives its sound to: the modem adapter."""

    def heard(self, audio: bytes, at_ms: int) -> None: ...


class BenchDevice:
    """One station's sound device: ``play`` and ``stop`` as the adapter needs them."""

    uncertainty_ms = 1  # its times are rounded to a millisecond
    measured = True

    def __init__(self, bench: AudioBench, name: str, clock: Clock) -> None:
        self.bench = bench
        self.name = name
        self.clock = clock
        self.listener: Listener | None = None
        self._burst: tuple[object, int, int] | None = None  # (its mark, start ms, samples)

    def play(
        self,
        audio: bytes,
        lead_samples: int,
        started: Callable[[int], None],
        ended: Callable[[int], None],
    ) -> None:
        sim, samples, mark = self.bench.sim, len(audio) // 2, object()
        start = sim.now_ms + OUTPUT_LATENCY_MS + lead_samples // _PER_MS
        self._burst = (mark, start, samples)
        self.bench.channel.send(self.name, start * _PER_MS, audio)

        def report(call: Callable[[int], None], over: bool) -> None:
            if self._burst is not None and self._burst[0] is mark:
                self._burst = None if over else self._burst
                call(self.clock.monotonic_ms())

        sim.schedule(start, lambda: report(started, False))
        sim.schedule(start + -(-samples // _PER_MS), lambda: report(ended, True))

    def stop(self) -> int:
        if self._burst is None:
            return 0
        (_, start, samples), self._burst = self._burst, None
        now = self.bench.sim.now_ms
        self.bench.channel.stop(self.name, now * _PER_MS)
        return min(samples, max(0, now - start) * _PER_MS)


class AudioBench:
    """The devices of a run and the channel between them."""

    def __init__(self, sim: Simulation, channel: AudioChannel) -> None:
        self.sim = sim
        self.channel = channel
        self.devices: dict[str, BenchDevice] = {}
        sim.schedule(sim.now_ms + PIECE_MS, self._tick)

    def device(self, name: str, clock: Clock) -> BenchDevice:
        self.devices[name] = BenchDevice(self, name, clock)
        return self.devices[name]

    def _tick(self) -> None:
        now = self.sim.now_ms
        for device in self.devices.values():
            if device.listener is not None:
                audio = self.channel.listen(
                    device.name, (now - PIECE_MS) * _PER_MS, PIECE_MS * _PER_MS
                )
                device.listener.heard(audio, device.clock.monotonic_ms())
        self.channel.forget_before((now - FORGET_AFTER_MS) * _PER_MS)
        self.sim.schedule(now + PIECE_MS, self._tick)


if TYPE_CHECKING:
    from pyrsos.adapters.datac.adapter import AudioDevice

    def _conforms(device: BenchDevice) -> AudioDevice:
        return device  # mypy proves the bench device is an AudioDevice
