# SPDX-License-Identifier: AGPL-3.0-or-later
"""CRC-32C (Castagnoli) of spec 4.3: table-driven pure Python, optional accelerator.

The pure-Python path is always available and is the reference (Guide 2). When the
optional ``crc32c`` package is installed (``pip install pyrsos[fast]``) it is used
instead, but only after it reproduces the spec check value at import; otherwise
the pure path stays in use. Both paths are tested against the golden vectors.

``crc32c(data, value)`` follows the ``zlib.crc32`` convention: ``value`` is the
result of a previous call, so a CRC can be computed over several pieces.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from typing import Final, TypeAlias

from pyrsos.codec.constants import (
    CRC32C_CHECK,
    CRC32C_INIT,
    CRC32C_POLY_REFLECTED,
    CRC32C_XOROUT,
    CRC_SIZE,
)

Bytes: TypeAlias = bytes | bytearray | memoryview
CrcFunction = Callable[[Bytes, int], int]

_CHECK_INPUT: Final = b"123456789"  # spec 4.3: check value input


def _make_table() -> tuple[int, ...]:
    # spec 4.3: reflected polynomial, so the table is built LSB first.
    table = []
    for n in range(256):
        crc = n
        for _ in range(8):
            crc = (crc >> 1) ^ CRC32C_POLY_REFLECTED if crc & 1 else crc >> 1
        table.append(crc)
    return tuple(table)


_TABLE: Final = _make_table()


def crc32c_python(data: Bytes, value: int = 0) -> int:
    """CRC-32C of ``data`` continuing from ``value``; pure Python, one table lookup per byte."""
    table = _TABLE
    # spec 4.3: initial value and final XOR are both 0xFFFFFFFF; undoing the final
    # XOR of ``value`` makes the function resumable.
    crc = (value & 0xFFFFFFFF) ^ CRC32C_INIT
    for b in memoryview(data).cast("B"):
        crc = (crc >> 8) ^ table[(crc ^ b) & 0xFF]
    return crc ^ CRC32C_XOROUT


def load_accelerator(module: str = "crc32c") -> CrcFunction | None:
    """The accelerated CRC function of the optional package, or None.

    None when the package is missing or when it does not reproduce the spec 4.3
    check value: a wrong accelerator must never decide which frames are discarded.
    """
    try:
        mod = importlib.import_module(module)
    except ImportError:
        return None
    fn = getattr(mod, "crc32c", None)
    if not callable(fn):
        return None

    def accelerated(data: Bytes, value: int = 0) -> int:
        return int(fn(data, value))

    try:
        ok = accelerated(_CHECK_INPUT, 0) == CRC32C_CHECK
        # Continuation must agree with the reference too (zlib-style ``value``).
        ok = ok and accelerated(b"6789", crc32c_python(b"12345")) == CRC32C_CHECK
    except Exception:  # any failure of an optional native module means "not usable"
        return None
    return accelerated if ok else None


_ACCELERATOR: Final = load_accelerator()

#: Name of the implementation in use: "crc32c" (accelerated) or "python".
BACKEND: Final = "python" if _ACCELERATOR is None else "crc32c"


def crc32c(data: Bytes, value: int = 0) -> int:
    """CRC-32C of ``data`` (spec 4.3), continuing from ``value``."""
    if _ACCELERATOR is not None:
        return _ACCELERATOR(data, value)
    return crc32c_python(data, value)


def append_crc(data: Bytes) -> bytes:
    """``data`` followed by its CRC-32C, big-endian (spec 1, 4.3): a complete frame."""
    return bytes(data) + crc32c(data).to_bytes(CRC_SIZE, "big")


def crc_ok(frame: Bytes) -> bool:
    """True when the last 4 bytes are the CRC-32C of all preceding bytes (spec 4.3).

    A frame shorter than the CRC itself never passes. Length checks against the
    envelope belong to validation step 1 (spec 5.4) and run before this.
    """
    mv = memoryview(frame).cast("B")
    if len(mv) < CRC_SIZE:
        return False
    return crc32c(mv[:-CRC_SIZE]) == int.from_bytes(mv[-CRC_SIZE:], "big")
