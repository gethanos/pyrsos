# SPDX-License-Identifier: AGPL-3.0-or-later
"""The ARDOP modem of ardopcf, as a library built by ``tools/ardop/build.sh``.

One frame becomes the audio of one burst, and audio becomes frames. The library
holds the modem alone: no connections, sound device, host interface or PTT.
Audio is mono, 16-bit in the machine's byte order, at 8,000 samples a second,
held in ``bytes``; the modem's own rate is 12,000, and the change between them is
made here. It needs NumPy (the ``modem`` extra).

The library keeps its state in global variables. Each ``ArdopModem`` therefore
loads a copy of its own, which stays loaded until the program ends.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

SAMPLE_RATE = 8_000
SAMPLE_BYTES = 2
MODEM_RATE = 12_000
INTERFACE = 1
_MOST_AT_ONCE = 600  # samples at the modem's rate: 50 ms
_LONGEST_BURST = 5 * MODEM_RATE
PAYLOAD_BYTES = 64  # of an ARDOP frame of the type 4PSK.200.100, the only one used


class ArdopError(Exception):
    """The library is missing or is another version."""


@dataclass(frozen=True, slots=True)
class Received:
    """The end of a burst. ``payload`` is None when a checksum failed."""

    payload: bytes | None
    end_sample: int  # samples taken from the audio when it was complete
    quality: int  # the modem's own figure, 0 to 100


class _Result(ctypes.Structure):
    _fields_ = (
        ("ok", ctypes.c_int),
        ("length", ctypes.c_int),
        ("quality", ctypes.c_int),
        ("heard", ctypes.c_longlong),
        ("data", ctypes.c_ubyte * PAYLOAD_BYTES),
    )


class Resampler:
    """Changes the rate of a stream by ``up / down``; the pieces do not matter."""

    TAPS = 24  # input samples in each output sample

    def __init__(self, up: int, down: int) -> None:
        self._up, self._down = up, down
        length = self.TAPS * up
        cutoff = 0.42 / max(1.0, down / up)  # of the input rate: 3.4 kHz either way
        time = (np.arange(length) - (length - 1) / 2) / up
        taps = 2 * cutoff * np.sinc(2 * cutoff * time) * np.blackman(length)
        # One row for each phase, the oldest input sample first; each sums to 1.
        rows = taps.reshape(self.TAPS, up).T[:, ::-1]
        self._rows = rows / rows.sum(axis=1, keepdims=True)
        self._input = np.zeros(self.TAPS - 1)
        self._at = 0  # the next output sample's place, in steps of 1 / up

    def feed(self, samples: np.ndarray) -> np.ndarray:
        self._input = np.concatenate([self._input, samples])
        ready = len(self._input) - self.TAPS + 1
        if ready <= 0:
            return np.zeros(0)
        places = np.arange(self._at, ready * self._up, self._down)
        first, phase = np.divmod(places, self._up)
        windows = np.lib.stride_tricks.sliding_window_view(self._input, self.TAPS)
        out: np.ndarray = np.einsum("ij,ij->i", windows[first], self._rows[phase])
        self._at += len(places) * self._down - ready * self._up
        self._input = self._input[ready:]
        return out


def library_path() -> str | None:
    """Where the library is: PYRSOS_ARDOP, or where the system keeps it."""
    return os.environ.get("PYRSOS_ARDOP") or ctypes.util.find_library("pyrsos-ardop")


def _load(path: str | None) -> ctypes.CDLL:
    """A copy of the library with global variables of its own."""
    if path is None:
        raise ArdopError("the ARDOP library is not installed")
    with tempfile.TemporaryDirectory() as directory:
        copy = Path(directory) / "libpyrsos-ardop.so"
        try:
            shutil.copyfile(path, copy)
            lib = ctypes.CDLL(str(copy))
            lib.pyrsos_ardop_open.argtypes = [ctypes.c_int] * 3
            lib.pyrsos_ardop_open.restype = None
            samples = ctypes.c_char_p
            lib.pyrsos_ardop_modulate.argtypes = [
                samples,
                ctypes.c_int,
                ctypes.c_void_p,
                ctypes.c_int,
            ]
            lib.pyrsos_ardop_hear.argtypes = [samples, ctypes.c_int]
            lib.pyrsos_ardop_hear.restype = None
            lib.pyrsos_ardop_result_next.argtypes = [ctypes.POINTER(_Result)]
            version = int(lib.pyrsos_ardop_version())
        except (OSError, AttributeError) as e:
            raise ArdopError(f"{path} is no ARDOP library: {e}") from e
    if version != INTERFACE:
        raise ArdopError(f"{path}: interface {version}, needs {INTERFACE}")
    return lib


class ArdopModem:
    """Makes bursts and receives them."""

    LEADER_MS = 240  # ardopcf's own values
    TRAILER_MS = 20

    def __init__(self, path: str | None = None, busy_hold_ms: int = 500) -> None:
        """``busy_hold_ms``: how long the channel stays busy after its last signal."""
        self._lib = _load(path or library_path())
        self._hold_ms = busy_hold_ms
        self.reset()

    def reset(self) -> None:
        """Starts listening afresh."""
        self._lib.pyrsos_ardop_open(self.LEADER_MS, self.TRAILER_MS, self._hold_ms)
        self._to_modem = Resampler(3, 2)

    # ------------------------------------------------------------ transmitting

    def modulate(self, payload: bytes) -> bytes:
        """The audio of one burst. ARDOP sends the length, so ``payload`` may be
        shorter than the most it takes; the burst is not."""
        if not 1 <= len(payload) <= PAYLOAD_BYTES:
            raise ValueError(f"a burst takes 1 to {PAYLOAD_BYTES} bytes, not {len(payload)}")
        out = np.zeros(_LONGEST_BURST, np.int16)
        count = self._lib.pyrsos_ardop_modulate(payload, len(payload), out.ctypes.data, len(out))
        if count <= 0:
            raise ArdopError(f"the modem made no burst ({count})")
        burst = np.concatenate([out[:count], np.zeros(Resampler.TAPS)])
        audio = Resampler(2, 3).feed(burst)
        return np.clip(np.rint(audio), -32_768, 32_767).astype(np.int16).tobytes()

    # --------------------------------------------------------------- receiving

    def receive(self, audio: bytes) -> list[Received]:
        """The bursts that ended in the next piece of audio."""
        heard = self._to_modem.feed(np.frombuffer(audio, np.int16).astype(np.float64))
        samples = np.clip(np.rint(heard), -32_768, 32_767).astype(np.int16)
        for at in range(0, len(samples), _MOST_AT_ONCE):
            piece = samples[at : at + _MOST_AT_ONCE]
            self._lib.pyrsos_ardop_hear(piece.tobytes(), len(piece))
        found = []
        result = _Result()
        while self._lib.pyrsos_ardop_result_next(ctypes.byref(result)):
            payload = bytes(result.data[: result.length]) if result.ok else None
            end = result.heard * SAMPLE_RATE // MODEM_RATE
            found.append(Received(payload, end, result.quality))
        return found

    @property
    def busy(self) -> bool:
        """The modem's own detector: something is on the channel."""
        return bool(self._lib.pyrsos_ardop_busy())

    @property
    def in_burst(self) -> bool:
        """A frame is being received."""
        return bool(self._lib.pyrsos_ardop_in_frame())
