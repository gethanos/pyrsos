# SPDX-License-Identifier: AGPL-3.0-or-later
"""An audio channel between modems (T7.2; decision 0111).

Where ``sim/channel.py`` decides what becomes of a burst, this channel carries
its sound: a receiving modem gets the samples a radio would give it, and what it
decodes is its own doing. It needs NumPy (the ``modem`` extra).

Each direction between two stations is an ``AudioPath`` with its own level,
fading and frequency offset. Fading is the Watterson model of ITU-R F.1487: two
paths a fixed delay apart, each with a gain that is complex Gaussian with a
Gaussian Doppler spectrum, whose spread is twice its standard deviation. Bursts
that overlap at a receiver add up. Noise is white and Gaussian over the whole
band, at a fixed level, so a path's signal-to-noise ratio sets the signal's level.

Nothing here runs in real time: ``listen`` gives any stretch of a station's
audio when asked. A path's fading and a station's noise depend only on the seed
and the time, never on what is sent or on how the audio is read (decision 0097).
"""

from __future__ import annotations

import math
import zlib
from dataclasses import dataclass, field, replace

import numpy as np
from numpy.typing import NDArray

SAMPLE_RATE = 8_000
SNR_BANDWIDTH_HZ = 3_000
NOISE_RMS = 200.0  # of 32,767: room for a strong signal above it, resolution below
_BLOCK = 1_024  # random values drawn at a time, each block from its own generator

Samples = NDArray[np.float64]
Complex = NDArray[np.complex128]


@dataclass(frozen=True, slots=True)
class Multipath:
    """Two paths of equal mean power (ITU-R F.1487)."""

    delay_ms: float
    spread_hz: float

    def __post_init__(self) -> None:
        if self.delay_ms < 0 or self.spread_hz <= 0:
            raise ValueError("multipath needs a delay of 0 or more and a spread above 0")


# ITU-R F.1487, middle latitudes.
QUIET = Multipath(0.5, 0.1)
MODERATE = Multipath(1.0, 0.5)
DISTURBED = Multipath(2.0, 1.0)


@dataclass(frozen=True, slots=True)
class AudioPath:
    """How a burst arrives. ``snr_db`` compares the burst's own mean power, averaged
    over the fading, with the noise in 3 kHz; the silence around it does not count."""

    snr_db: float
    multipath: Multipath | None = None
    offset_hz: float = 0.0
    latency_ms: int = 0


@dataclass(frozen=True, slots=True)
class _Arrival:
    source: str
    start: int  # the receiver's sample at which it begins
    signal: Complex  # analytic, of mean power 1, padded by the second path's delay
    path: AudioPath


def _unit_power(audio: bytes) -> Samples:
    burst = np.frombuffer(audio, np.int16).astype(np.float64)
    power = float(np.mean(burst**2)) if len(burst) else 0.0
    if power == 0.0:
        raise ValueError("a burst has to have a sound")
    normal: Samples = burst / math.sqrt(power)
    return normal


def _white(seed: int, name: str, start: int, count: int) -> Samples:
    """``count`` standard normal values of the stream ``name`` from ``start`` on."""
    key = zlib.crc32(name.encode())
    first, last = start // _BLOCK, (start + count - 1) // _BLOCK
    blocks = [
        np.random.default_rng((seed, key, abs(b), int(b < 0))).standard_normal(_BLOCK)
        for b in range(first, last + 1)
    ]
    at = start - first * _BLOCK
    return np.concatenate(blocks)[at : at + count]


def fading(seed: int, name: str, spread_hz: float, start: int, count: int) -> Complex:
    """One path's gain at ``count`` samples from ``start``, of mean power 1.

    White noise at a low rate, shaped by a filter whose power response is the
    Gaussian Doppler spectrum, and joined by straight lines."""
    rate = 64 * max(1.0, spread_hz)
    # The amplitude response is the square root of the spectrum: a Gaussian
    # wider by the square root of 2, and so is a Gaussian in time.
    width = rate / (2 * math.pi * (spread_hz / 2) * math.sqrt(2))
    reach = math.ceil(5 * width)
    shape = np.exp(-(np.arange(-reach, reach + 1) ** 2) / (2 * width**2))
    shape /= math.sqrt(2 * float(np.sum(shape**2)))
    at = (start + np.arange(count)) * (rate / SAMPLE_RATE)
    first, last = math.floor(at[0]), math.floor(at[-1]) + 1
    real, imaginary = (
        np.convolve(
            _white(seed, f"{name}/{part}", first - reach, last - first + 1 + 2 * reach),
            shape,
            "valid",
        )
        for part in ("re", "im")
    )
    grid = np.arange(first, last + 1)
    gain: Complex = np.interp(at, grid, real) + 1j * np.interp(at, grid, imaginary)
    return gain


def _analytic(audio: Samples) -> Complex:
    """The signal without its negative frequencies, to turn and shift its phase."""
    spectrum = np.fft.fft(audio)
    half = len(audio) // 2
    spectrum[1 : (len(audio) + 1) // 2] *= 2
    spectrum[half + 1 :] = 0
    signal: Complex = np.fft.ifft(spectrum)
    return signal


@dataclass
class AudioChannel:
    """The air between named stations, as sound."""

    seed: int
    _paths: dict[tuple[str, str], AudioPath] = field(default_factory=dict)
    _arrivals: dict[str, list[_Arrival]] = field(default_factory=dict)

    def set_path(self, source: str, receiver: str, path: AudioPath) -> None:
        """How ``receiver`` hears ``source`` from now on; without a path, not at all."""
        self._paths[(source, receiver)] = path

    def send(self, source: str, start: int, audio: bytes) -> None:
        """``source`` sends a burst whose first sample leaves at ``start``."""
        burst = _unit_power(audio)
        for (sender, receiver), path in self._paths.items():
            if sender == source:
                self._arrive(source, receiver, start, burst, path)

    def send_to(
        self, source: str, receiver: str, start: int, audio: bytes, path: AudioPath
    ) -> None:
        """The same to one receiver, over ``path``."""
        self._arrive(source, receiver, start, _unit_power(audio), path)

    def _arrive(
        self, source: str, receiver: str, start: int, burst: Samples, path: AudioPath
    ) -> None:
        padded = np.concatenate([burst, np.zeros(_delay(path))])
        begins = start + path.latency_ms * SAMPLE_RATE // 1_000
        arrival = _Arrival(source, begins, _analytic(padded), path)
        self._arrivals.setdefault(receiver, []).append(arrival)

    def deafen(self, receiver: str) -> None:
        """``receiver`` hears nothing more of the bursts under way: it is on another
        frequency."""
        self._arrivals.pop(receiver, None)

    def stop(self, source: str, sample: int) -> None:
        """``source`` falls silent at ``sample``, in the middle of a burst."""
        for receiver, arrivals in self._arrivals.items():
            self._arrivals[receiver] = [
                self._cut(a, sample) if a.source == source else a for a in arrivals
            ]

    @staticmethod
    def _cut(arrival: _Arrival, sample: int) -> _Arrival:
        end = sample + arrival.path.latency_ms * SAMPLE_RATE // 1_000
        return replace(arrival, signal=arrival.signal[: max(0, end - arrival.start)])

    def listen(self, receiver: str, start: int, count: int) -> bytes:
        """What ``receiver`` hears in ``count`` samples from ``start``."""
        if count <= 0:
            return b""
        heard = NOISE_RMS * _white(self.seed, f"noise {receiver}", start, count)
        for arrival in self._arrivals.get(receiver, ()):
            first = max(start, arrival.start)
            last = min(start + count, arrival.start + len(arrival.signal))
            if first < last:
                heard[first - start : last - start] += self._sound(
                    arrival, receiver, first, last - first
                )
        return np.clip(np.rint(heard), -32_768, 32_767).astype(np.int16).tobytes()

    def forget_before(self, sample: int) -> None:
        """Drops the bursts that ended before ``sample``, which is not listened to again."""
        for receiver, arrivals in self._arrivals.items():
            self._arrivals[receiver] = [a for a in arrivals if a.start + len(a.signal) > sample]

    def _sound(self, arrival: _Arrival, receiver: str, start: int, count: int) -> Samples:
        path, at = arrival.path, start - arrival.start
        signal = arrival.signal[at : at + count]
        if path.multipath is not None:
            delay, spread = _delay(path), path.multipath.spread_hz
            name = f"{arrival.source}>{receiver}"
            late = np.zeros(count, np.complex128)  # the signal, `delay` samples behind
            quiet = min(count, max(0, delay - at))
            late[quiet:] = arrival.signal[at + quiet - delay : at + count - delay]
            signal = (
                fading(self.seed, f"{name}/0", spread, start, count) * signal
                + fading(self.seed, f"{name}/1", spread, start, count) * late
            ) / math.sqrt(2)
        if path.offset_hz:
            time = (start + np.arange(count)) / SAMPLE_RATE
            signal = signal * np.exp(2j * math.pi * path.offset_hz * time)
        noise_in_3_khz = NOISE_RMS * math.sqrt(SNR_BANDWIDTH_HZ / (SAMPLE_RATE / 2))
        level = noise_in_3_khz * 10 ** (path.snr_db / 20)
        sound: Samples = level * signal.real
        return sound


def _delay(path: AudioPath) -> int:
    """The second path's delay, in samples."""
    return round(path.multipath.delay_ms * SAMPLE_RATE / 1_000) if path.multipath else 0
