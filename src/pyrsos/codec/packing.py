# SPDX-License-Identifier: AGPL-3.0-or-later
"""Packed records (spec 7.2): the bytes of a whole record as raw DEFLATE, RFC 1951."""

from __future__ import annotations

import zlib

RAW = -15  # no header and no checksum: every frame has its CRC


class Unreadable(ValueError):
    """What came is not one whole packed record."""


class TooLong(ValueError):
    """The record is longer than this station takes."""


def packed(record: bytes) -> bytes | None:
    """``record`` packed, or None if that makes it no shorter."""
    pack = zlib.compressobj(9, zlib.DEFLATED, RAW, 9)
    out = pack.compress(record) + pack.flush()
    return out if len(out) < len(record) else None


def unpacked(data: bytes, longest: int) -> bytes:
    """The record, of ``longest`` bytes at most; no more than that is ever unpacked."""
    unpack = zlib.decompressobj(RAW)
    try:
        record = unpack.decompress(data, longest + 1)
    except zlib.error as e:
        raise Unreadable(str(e)) from None
    if len(record) > longest:
        raise TooLong
    if not unpack.eof or unpack.unused_data or not record:
        raise Unreadable("not one whole record")
    return record
