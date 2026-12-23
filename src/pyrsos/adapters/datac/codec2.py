# SPDX-License-Identifier: AGPL-3.0-or-later
"""The raw data modes of the codec2 library (T7.2; decisions 0110, 0111).

The library turns one payload of a fixed size into the audio of one burst, and
audio back into payloads. It knows nothing of sessions, of sound devices or of
PTT. Audio is mono, 16-bit in the machine's byte order, at 8,000 samples a
second, held in ``bytes``.

A ``DatacModem`` receives one mode. A station that listens for several modes
opens one for each and gives them all the same audio.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
from array import array
from dataclasses import dataclass
from enum import Enum

SAMPLE_RATE = 8_000
SAMPLE_BYTES = 2
# The first interface version whose waveforms were compared with the later ones
# and found the same (decision 0111).
MIN_INTERFACE = 15
_CRC_BYTES = 2
_RX_SYNC, _RX_BIT_ERRORS = 0x2, 0x8  # freedv_api.h: FREEDV_RX_SYNC, FREEDV_RX_BIT_ERRORS


class Codec2Error(Exception):
    """The library is missing, too old, or lacks a mode."""


class DatacMode(Enum):
    """A mode: the library's number for it, its payload and its bandwidth."""

    DATAC4 = (18, 54, 250)
    DATAC3 = (12, 126, 500)
    DATAC1 = (10, 510, 1_700)

    def __init__(self, number: int, payload_bytes: int, bandwidth_hz: int) -> None:
        self.number = number
        self.payload_bytes = payload_bytes
        self.bandwidth_hz = bandwidth_hz


@dataclass(frozen=True, slots=True)
class Received:
    """The end of a burst. ``payload`` is None when its checksum failed."""

    payload: bytes | None
    end_sample: int  # samples taken from the audio when it was complete
    snr_db: float  # the modem's own estimate, in 3 kHz


def library_path() -> str | None:
    """Where the library is: PYRSOS_CODEC2, or where the system keeps it."""
    return os.environ.get("PYRSOS_CODEC2") or ctypes.util.find_library("codec2")


class Codec2:
    """The loaded library."""

    def __init__(self, path: str | None = None) -> None:
        path = path or library_path()
        if path is None:
            raise Codec2Error("the codec2 library is not installed")
        try:
            lib = ctypes.CDLL(path)
            self._declare(lib)
        except (OSError, AttributeError) as e:
            raise Codec2Error(f"{path} is no codec2 library with data modes: {e}") from e
        self.lib = lib
        self.interface = int(lib.freedv_get_version())
        if self.interface < MIN_INTERFACE:
            raise Codec2Error(f"{path}: interface {self.interface}, needs {MIN_INTERFACE}")

    @staticmethod
    def _declare(lib: ctypes.CDLL) -> None:
        handle, pointer, integer = ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int
        signatures: dict[str, tuple[object, list[object]]] = {
            "freedv_get_version": (integer, []),
            "freedv_open": (handle, [integer]),
            "freedv_close": (None, [handle]),
            "freedv_set_frames_per_burst": (None, [handle, integer]),
            "freedv_get_bits_per_modem_frame": (integer, [handle]),
            "freedv_get_n_tx_preamble_modem_samples": (integer, [handle]),
            "freedv_get_n_tx_modem_samples": (integer, [handle]),
            "freedv_get_n_tx_postamble_modem_samples": (integer, [handle]),
            "freedv_rawdatapreambletx": (integer, [handle, pointer]),
            "freedv_rawdatatx": (None, [handle, pointer, pointer]),
            "freedv_rawdatapostambletx": (integer, [handle, pointer]),
            "freedv_nin": (integer, [handle]),
            "freedv_rawdatarx": (integer, [handle, pointer, pointer]),
            "freedv_get_rx_status": (integer, [handle]),
            "freedv_get_modem_stats": (None, [handle, pointer, pointer]),
            "freedv_gen_crc16": (ctypes.c_ushort, [pointer, integer]),
        }
        for name, (result, arguments) in signatures.items():
            function = getattr(lib, name)
            function.restype = result
            function.argtypes = arguments

    def modem(self, mode: DatacMode) -> DatacModem:
        return DatacModem(self, mode)


class DatacModem:
    """One mode: the audio of a burst, and a receiver for its bursts."""

    def __init__(self, codec2: Codec2, mode: DatacMode) -> None:
        self.mode = mode
        self._lib = lib = codec2.lib
        self._modem: int | None = lib.freedv_open(mode.number)
        if not self._modem:
            raise Codec2Error(f"the codec2 library has no {mode.name}")
        lib.freedv_set_frames_per_burst(self._modem, 1)
        frame = lib.freedv_get_bits_per_modem_frame(self._modem) // 8
        if frame != mode.payload_bytes + _CRC_BYTES:
            self.close()
            raise Codec2Error(f"{mode.name} carries {frame - _CRC_BYTES} bytes in this library")
        self._frame = ctypes.create_string_buffer(frame)
        self._pending = b""
        self._taken = 0

    def close(self) -> None:
        if self._modem:
            self._lib.freedv_close(self._modem)
        self._modem = None

    @property
    def burst_samples(self) -> int:
        lib, modem = self._lib, self._modem
        return int(
            lib.freedv_get_n_tx_preamble_modem_samples(modem)
            + lib.freedv_get_n_tx_modem_samples(modem)
            + lib.freedv_get_n_tx_postamble_modem_samples(modem)
        )

    def modulate(self, payload: bytes) -> bytes:
        """The audio of one burst: preamble, the payload, postamble."""
        if len(payload) != self.mode.payload_bytes:
            raise ValueError(f"{self.mode.name} takes {self.mode.payload_bytes} bytes")
        lib, modem = self._lib, self._modem
        crc = lib.freedv_gen_crc16(payload, len(payload))
        frame = payload + int(crc).to_bytes(_CRC_BYTES, "big")
        preamble = self._samples(lib.freedv_get_n_tx_preamble_modem_samples(modem))
        data = self._samples(lib.freedv_get_n_tx_modem_samples(modem))
        postamble = self._samples(lib.freedv_get_n_tx_postamble_modem_samples(modem))
        lib.freedv_rawdatapreambletx(modem, preamble)
        lib.freedv_rawdatatx(modem, data, frame)
        lib.freedv_rawdatapostambletx(modem, postamble)
        return bytes(preamble) + bytes(data) + bytes(postamble)

    @staticmethod
    def _samples(count: int) -> ctypes.Array[ctypes.c_short]:
        return (ctypes.c_short * count)()

    def receive(self, audio: bytes) -> list[Received]:
        """Takes the next piece of audio, of any length; returns the bursts that ended."""
        lib, modem, found = self._lib, self._modem, []
        self._pending += audio
        at = 0
        while True:
            count = lib.freedv_nin(modem)
            if len(self._pending) - at < count * SAMPLE_BYTES:
                break
            piece = self._pending[at : at + count * SAMPLE_BYTES]
            at += len(piece)
            self._taken += count
            size = lib.freedv_rawdatarx(modem, self._frame, piece)
            if lib.freedv_get_rx_status(modem) & _RX_BIT_ERRORS:
                found.append(Received(None, self._taken, self._snr_db()))
            elif size > 0:
                payload = self._frame.raw[: self.mode.payload_bytes]
                found.append(Received(payload, self._taken, self._snr_db()))
        self._pending = self._pending[at:]
        return found

    @property
    def in_burst(self) -> bool:
        """The receiver has found the start of a burst and not yet its end."""
        return bool(self._lib.freedv_get_rx_status(self._modem) & _RX_SYNC)

    def _snr_db(self) -> float:
        sync, snr = ctypes.c_int(), ctypes.c_float()
        self._lib.freedv_get_modem_stats(self._modem, ctypes.byref(sync), ctypes.byref(snr))
        return round(snr.value, 1)


def seconds(audio: bytes) -> float:
    """How long a piece of audio lasts."""
    return len(audio) / SAMPLE_BYTES / SAMPLE_RATE


def silence(samples: int) -> bytes:
    return array("h", [0]).tobytes() * samples
