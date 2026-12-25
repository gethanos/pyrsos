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
from pyrsos.sim.audio import SAMPLE_RATE, AudioChannel, AudioPath, Multipath
from pyrsos.sim.runner import Simulation

PIECE_MS = 50
OUTPUT_LATENCY_MS = 20
FORGET_AFTER_MS = 30_000  # longer than any burst and any path
_PER_MS = SAMPLE_RATE // 1_000


class Listener(Protocol):
    """What a device gives its sound to: the modem adapter."""

    @property
    def busy(self) -> bool: ...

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
        self.bench.carry(self.name, start, audio)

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

    def carry(self, name: str, start_ms: int, audio: bytes) -> None:
        """Puts a station's burst on the air from ``start_ms`` on."""
        self.channel.send(name, start_ms * _PER_MS, audio)

    def device(self, name: str, clock: Clock) -> BenchDevice:
        self.devices[name] = BenchDevice(self, name, clock)
        return self.devices[name]

    def worth_hearing(self, device: BenchDevice, now_ms: int) -> bool:
        return True

    def _tick(self) -> None:
        now = self.sim.now_ms
        for device in self.devices.values():
            if device.listener is not None and self.worth_hearing(device, now):
                audio = self.channel.listen(
                    device.name, (now - PIECE_MS) * _PER_MS, PIECE_MS * _PER_MS
                )
                device.listener.heard(audio, device.clock.monotonic_ms())
        self.channel.forget_before((now - FORGET_AFTER_MS) * _PER_MS)
        self.sim.schedule(now + PIECE_MS, self._tick)


class ScenarioBench(AudioBench):
    """The sound of the simulator's own channel (decision 0117): ``sim.channel``
    decides for each burst where it arrives, when, how strong and whether at all,
    and on which dial; this makes it audible. What only a simulated burst can do,
    arrive twice, is left out.

    A modem does nothing in noise, so an empty channel is not played: devices hear
    from the start of a burst to ``tail_ms`` after the last one, and on while their
    modem finds the channel busy: noise alone does that now and then, and only more
    sound ends it. That makes long scenarios possible."""

    TAIL_MS = 2_500  # the receivers and the busy detector have settled by then

    def __init__(
        self, sim: Simulation, multipath: Multipath | None = None, tail_ms: int = TAIL_MS
    ) -> None:
        super().__init__(sim, AudioChannel(sim.seed))
        self.tail_ms = tail_ms
        self.multipath = multipath
        self.sent_until: dict[str, int] = {}  # when each station's last burst ends
        self._hear_until: dict[str, int] = {}

    def device(self, name: str, clock: Clock) -> BenchDevice:
        self.listen_for(name, self.tail_ms)  # a first assessment of the channel
        return super().device(name, clock)

    def listen_for(self, name: str, ms: int) -> None:
        self._hear_until[name] = max(self._hear_until.get(name, 0), self.sim.now_ms + ms)

    def carry(self, name: str, start_ms: int, audio: bytes) -> None:
        end_ms = start_ms + len(audio) // 2 // _PER_MS
        self.sent_until[name] = end_ms
        until = {name: end_ms}  # only those the burst reaches have anything to hear
        for delivery in self.sim.channel.transmit(name, b"", start_ms, end_ms):
            here = self.sim.channel.dial_at(delivery.dst, delivery.start_ms) == delivery.dial_hz
            if delivery.copy or not here:
                continue
            path = AudioPath(
                delivery.snr_db, self.multipath, latency_ms=delivery.start_ms - start_ms
            )
            self.channel.send_to(name, delivery.dst, start_ms * _PER_MS, audio, path)
            until[delivery.dst] = delivery.end_ms
        for station, last in until.items():
            self.listen_for(station, last + self.tail_ms - self.sim.now_ms)

    def retuned(self, name: str) -> None:
        """The station is on another dial: it hears nothing of what is under way."""
        self.channel.deafen(name)
        self.listen_for(name, self.tail_ms)

    def worth_hearing(self, device: BenchDevice, now_ms: int) -> bool:
        busy = device.listener is not None and device.listener.busy
        return busy or now_ms <= self._hear_until[device.name]


if TYPE_CHECKING:
    from pyrsos.adapters.sound import AudioDevice

    def _conforms(device: BenchDevice) -> AudioDevice:
        return device  # mypy proves the bench device is an AudioDevice
