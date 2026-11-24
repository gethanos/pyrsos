# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pyrsos-SIM burst format (spec Appendix A.3), the layer below Pyrsos frames.

A data burst carries 1 to 8 whole Pyrsos frames, each with a 2-byte length,
so the receiver recovers every frame with its exact boundaries (spec 3.5
item 2, 11.1). Rate bursts carry the receiver-driven rate exchange of A.5
and always use mode 0.
"""

from __future__ import annotations

import enum
import struct
from dataclasses import dataclass
from typing import TypeAlias

from pyrsos.adapters.sim.profile import (
    FRAMES_PER_BURST_MAX,
    FRAMES_PER_BURST_MIN,
    MAX_BURST_MS,
    MTU,
    RATE_BPS,
    ROBUST_MODE,
    airtime_ms,
)

_HEAD = struct.Struct(">BB")  # burst type, mode
_LENGTH = struct.Struct(">H")
_RATE_BODY = struct.Struct(">BB")  # transaction ID, requested mode


class BurstType(enum.IntEnum):
    DATA = 0x00
    RATE_REQUEST = 0x01
    RATE_ACCEPT = 0x02
    RATE_CONFIRM = 0x03


class BurstError(ValueError):
    """A burst that does not follow A.3."""


@dataclass(frozen=True, slots=True)
class DataBurst:
    mode: int
    frames: tuple[bytes, ...]  # whole Pyrsos frames, 1 to 8


@dataclass(frozen=True, slots=True)
class RateBurst:
    type: BurstType  # RATE_REQUEST, RATE_ACCEPT or RATE_CONFIRM
    transaction: int
    requested_mode: int


Burst: TypeAlias = DataBurst | RateBurst


def _check_mode(mode: int) -> None:
    if mode not in RATE_BPS:
        raise BurstError(f"unknown mode {mode} (A.2)")


def _check_data(burst: DataBurst) -> None:
    _check_mode(burst.mode)
    if not FRAMES_PER_BURST_MIN <= len(burst.frames) <= FRAMES_PER_BURST_MAX:
        raise BurstError(f"{len(burst.frames)} frames, not 1-8 (A.1)")
    for frame in burst.frames:
        if not 1 <= len(frame) <= MTU:
            raise BurstError(f"frame of {len(frame)} bytes, not 1-{MTU} (A.1)")


def encode_burst(burst: Burst) -> bytes:
    """The A.3 bytes of ``burst``; raises BurstError if it breaks A.1-A.3."""
    if isinstance(burst, DataBurst):
        _check_data(burst)
        out = bytearray(_HEAD.pack(BurstType.DATA, burst.mode))
        out.append(len(burst.frames))
        for frame in burst.frames:
            out += _LENGTH.pack(len(frame)) + frame
        if airtime_ms(len(out), burst.mode) > MAX_BURST_MS:
            raise BurstError(f"burst of {len(out)} bytes exceeds 10 s in mode {burst.mode} (A.1)")
        return bytes(out)
    if burst.type is BurstType.DATA:
        raise BurstError("a rate burst needs a rate burst type")
    _check_mode(burst.requested_mode)
    if not 0 <= burst.transaction <= 0xFF:
        raise BurstError(f"transaction ID {burst.transaction} outside one byte")
    return _HEAD.pack(burst.type, ROBUST_MODE) + _RATE_BODY.pack(
        burst.transaction, burst.requested_mode
    )


def decode_burst(data: bytes) -> Burst:
    """The burst in ``data``; raises BurstError for anything A.3 does not allow."""
    if len(data) < _HEAD.size:
        raise BurstError("shorter than a burst header")
    kind, mode = _HEAD.unpack_from(data)
    try:
        btype = BurstType(kind)
    except ValueError:
        raise BurstError(f"unknown burst type {kind}") from None
    if btype is not BurstType.DATA:
        if mode != ROBUST_MODE or len(data) != _HEAD.size + _RATE_BODY.size:
            raise BurstError("a rate burst is 4 bytes in mode 0 (A.3)")
        transaction, requested = _RATE_BODY.unpack_from(data, _HEAD.size)
        _check_mode(requested)
        return RateBurst(btype, transaction, requested)
    _check_mode(mode)
    pos = _HEAD.size
    if pos >= len(data):
        raise BurstError("data burst without a frame count")
    count = data[pos]
    pos += 1
    if not FRAMES_PER_BURST_MIN <= count <= FRAMES_PER_BURST_MAX:
        raise BurstError(f"frame count {count}, not 1-8 (A.3)")
    frames = []
    for _ in range(count):
        if pos + _LENGTH.size > len(data):
            raise BurstError("truncated frame length")
        (length,) = _LENGTH.unpack_from(data, pos)
        pos += _LENGTH.size
        if not 1 <= length <= MTU or pos + length > len(data):
            raise BurstError(f"frame length {length} invalid or past the end")
        frames.append(data[pos : pos + length])
        pos += length
    if pos != len(data):
        raise BurstError("bytes after the last frame")
    return DataBurst(mode, tuple(frames))
