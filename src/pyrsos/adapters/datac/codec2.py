# SPDX-License-Identifier: AGPL-3.0-or-later
"""The modem library: codec2's data modes and three shorter ones (decisions 0110, 0135).

The library turns one payload of a fixed size into the audio of one burst, and
audio back into payloads. It knows nothing of sessions, of sound devices or of
PTT. Audio is mono, 16-bit in the machine's byte order, at 8,000 samples a
second, held in ``bytes``.

It comes with Pyrsos, built from ``native/modem`` for the platforms below. On
others that script builds it, and PYRSOS_CODEC2 names the result.

A ``DatacModem`` receives one mode. A station that listens for several modes
opens one for each and gives them all the same audio.
"""

from __future__ import annotations

import ctypes
import os
import platform
import sys
from array import array
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

SAMPLE_RATE = 8_000
SAMPLE_BYTES = 2
INTERFACE = 1  # of the library's functions, native/modem/pyrsos_modem.c
SHIPPED = Path(__file__).with_name("lib")
_64_BIT = sys.maxsize > 2**32  # a 32-bit system can run on a 64-bit kernel


class Codec2Error(Exception):
    """The library is missing, is another one, or lacks a mode."""


class DatacMode(Enum):
    """A mode, under the library's name for it: its payload and its bandwidth."""

    DATAC4 = (54, 250)
    DATAC3 = (126, 500)
    DATAC1 = (510, 1_700)
    N30 = (30, 250)  # DATAC4's carriers in a shorter burst
    C54 = (54, 500)  # DATAC3's carriers, likewise the next
    C30 = (30, 500)

    def __init__(self, payload_bytes: int, bandwidth_hz: int) -> None:
        self.payload_bytes = payload_bytes
        self.bandwidth_hz = bandwidth_hz


@dataclass(frozen=True, slots=True)
class Received:
    """The end of a burst. ``payload`` is None when its checksum failed."""

    payload: bytes | None
    end_sample: int  # samples taken from the audio when it was complete
    snr_db: float  # the modem's own estimate, in 3 kHz


def library_path() -> str | None:
    """Where the library is: PYRSOS_CODEC2, or the one that came for this platform."""
    if path := os.environ.get("PYRSOS_CODEC2"):
        return path
    kind = {"win32": "dll", "darwin": "dylib"}.get(sys.platform, "so")
    shipped = SHIPPED / f"pyrsos-modem-{sys.platform}-{platform.machine()}.{kind}"
    return str(shipped) if _64_BIT and shipped.exists() else None


class Codec2:
    """The loaded library."""

    def __init__(self, path: str | None = None) -> None:
        path = path or library_path()
        if path is None:
            raise Codec2Error(
                f"Pyrsos has no modem library for {sys.platform} on {platform.machine()}"
            )
        try:
            lib = ctypes.CDLL(path)
            self._declare(lib)
        except (OSError, AttributeError) as e:
            raise Codec2Error(f"{path} is no modem library of Pyrsos: {e}") from e
        self.lib = lib
        if (found := lib.pyrsos_modem_interface()) != INTERFACE:
            raise Codec2Error(f"{path}: interface {found}, needs {INTERFACE}")

    @staticmethod
    def _declare(lib: ctypes.CDLL) -> None:
        modem, pointer, integer = ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int
        signatures: dict[str, tuple[object, list[object]]] = {
            "interface": (integer, []),
            "open": (modem, [ctypes.c_char_p]),
            "close": (None, [modem]),
            "payload_bytes": (integer, [modem]),
            "burst_samples": (integer, [modem]),
            "modulate": (None, [modem, pointer, pointer]),
            "samples_needed": (integer, [modem]),
            "receive": (integer, [modem, pointer, pointer]),
            "in_burst": (integer, [modem]),
            "snr_db": (ctypes.c_float, [modem]),
        }
        for name, (result, arguments) in signatures.items():
            function = getattr(lib, f"pyrsos_modem_{name}")
            function.restype = result
            function.argtypes = arguments

    def modem(self, mode: DatacMode) -> DatacModem:
        return DatacModem(self, mode)


class DatacModem:
    """One mode: the audio of a burst, and a receiver for its bursts."""

    def __init__(self, codec2: Codec2, mode: DatacMode) -> None:
        self.mode = mode
        self._lib = lib = codec2.lib
        self._modem: int | None = lib.pyrsos_modem_open(mode.name.encode())
        if not self._modem:
            raise Codec2Error(f"the modem library has no {mode.name}")
        carries = lib.pyrsos_modem_payload_bytes(self._modem)
        if carries != mode.payload_bytes:
            self.close()
            raise Codec2Error(f"{mode.name} carries {carries} bytes in this library")
        self._payload = ctypes.create_string_buffer(mode.payload_bytes)
        self._pending = b""
        self._taken = 0

    def close(self) -> None:
        if self._modem:
            self._lib.pyrsos_modem_close(self._modem)
        self._modem = None

    @property
    def burst_samples(self) -> int:
        return int(self._lib.pyrsos_modem_burst_samples(self._modem))

    def modulate(self, payload: bytes) -> bytes:
        """The audio of one burst: preamble, the payload, postamble."""
        if len(payload) != self.mode.payload_bytes:
            raise ValueError(f"{self.mode.name} takes {self.mode.payload_bytes} bytes")
        samples = (ctypes.c_short * self.burst_samples)()
        self._lib.pyrsos_modem_modulate(self._modem, payload, samples)
        return bytes(samples)

    def receive(self, audio: bytes) -> list[Received]:
        """Takes the next piece of audio, of any length; returns the bursts that ended."""
        lib, modem, found = self._lib, self._modem, []
        self._pending += audio
        at = 0
        while True:
            count = lib.pyrsos_modem_samples_needed(modem)
            if len(self._pending) - at < count * SAMPLE_BYTES:
                break
            piece = self._pending[at : at + count * SAMPLE_BYTES]
            at += len(piece)
            self._taken += count
            if result := lib.pyrsos_modem_receive(modem, piece, self._payload):
                payload = self._payload.raw if result > 0 else None
                found.append(Received(payload, self._taken, self._snr_db()))
        self._pending = self._pending[at:]
        return found

    @property
    def in_burst(self) -> bool:
        """The receiver has found the start of a burst and not yet its end."""
        return bool(self._lib.pyrsos_modem_in_burst(self._modem))

    def _snr_db(self) -> float:
        return round(float(self._lib.pyrsos_modem_snr_db(self._modem)), 1)


def seconds(audio: bytes) -> float:
    """How long a piece of audio lasts."""
    return len(audio) / SAMPLE_BYTES / SAMPLE_RATE


def silence(samples: int) -> bytes:
    return array("h", [0]).tobytes() * samples
