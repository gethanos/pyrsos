# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Pyrsos-DATAC block, the layer below Pyrsos frames (profile section 3; T7.3).

A burst carries one block of its mode's fixed size: a format byte, then items,
then zeros. An item is a whole Pyrsos frame or a link control item, so frames
keep their exact boundaries (spec 3.5 item 2, 11.1) and short ones share a burst.
"""

from __future__ import annotations

import enum
import struct
from dataclasses import dataclass
from typing import TypeAlias

from pyrsos.adapters.datac.profile import LADDER, MODES, MTU

FORMAT = 0x51
_CONTROL = 0x80  # codes from here on are link control items
_RATE = struct.Struct(">IBBB")  # Session ID, transaction ID, current and requested mode


class RateCode(enum.IntEnum):
    REQUEST = 0x81
    CONFIRM = 0x82


class BlockError(ValueError):
    """A block that does not follow the profile."""


@dataclass(frozen=True, slots=True)
class RateItem:
    code: RateCode
    session_id: int
    transaction: int
    current_mode: int
    requested_mode: int


Item: TypeAlias = bytes | RateItem  # a Pyrsos frame, or a rate item


def item_size(item: Item) -> int:
    """How many bytes of a block ``item`` takes."""
    return 1 + len(item) if isinstance(item, bytes) else 2 + _RATE.size


def room(mode: int) -> int:
    """How many bytes the items of a block in ``mode`` may take together."""
    return MODES[mode].waveform.payload_bytes - 1


def encode_block(mode: int, items: tuple[Item, ...]) -> bytes:
    """The block of ``mode`` that carries ``items``, in their order."""
    if mode not in MODES:
        raise BlockError(f"unknown mode {mode}")
    if not items:
        raise BlockError("a block without an item")
    out = bytearray([FORMAT])
    for item in items:
        out += _encode_item(item)
    if len(out) - 1 > room(mode):
        raise BlockError(f"items of {len(out) - 1} bytes, room for {room(mode)} in mode {mode}")
    return bytes(out).ljust(MODES[mode].waveform.payload_bytes, b"\0")


def _encode_item(item: Item) -> bytes:
    if isinstance(item, bytes):
        if not 1 <= len(item) <= MTU:
            raise BlockError(f"frame of {len(item)} bytes, not 1 to {MTU}")
        return bytes([len(item)]) + item
    _check_modes(item)
    if not 0 <= item.session_id <= 0xFFFFFFFF or not 0 <= item.transaction <= 0xFF:
        raise BlockError("Session ID or transaction ID out of range")
    body = _RATE.pack(item.session_id, item.transaction, item.current_mode, item.requested_mode)
    return bytes([item.code, len(body)]) + body


def decode_block(mode: int, block: bytes) -> tuple[Item, ...]:
    """The items of a block received in ``mode``, without the unknown ones.

    Raises BlockError for a block that breaks the profile: nothing of it is used."""
    if mode not in MODES or len(block) != MODES[mode].waveform.payload_bytes:
        raise BlockError(f"{len(block)} bytes are no block of mode {mode}")
    if block[0] != FORMAT:
        raise BlockError(f"format 0x{block[0]:02X}")
    items: list[Item] = []
    seen, at = 0, 1
    while at < len(block) and block[at] != 0:
        code = block[at]
        if code < _CONTROL:
            if code > MTU:
                raise BlockError(f"frame of {code} bytes, not 1 to {MTU}")
            start, end = at + 1, at + 1 + code
        else:
            if at + 1 == len(block):
                raise BlockError("a link control item without a length")
            start, end = at + 2, at + 2 + block[at + 1]
        if end > len(block):
            raise BlockError("an item past the end of the block")
        body = block[start:end]
        if code < _CONTROL:
            items.append(body)
        elif code in RateCode.__members__.values():
            items.append(_decode_rate(RateCode(code), body))
        seen, at = seen + 1, end
    if not seen:
        raise BlockError("a block without an item")
    if any(block[at:]):
        raise BlockError("padding that is not zero")
    return tuple(items)


def _decode_rate(code: RateCode, body: bytes) -> RateItem:
    if len(body) != _RATE.size:
        raise BlockError(f"rate item of {len(body)} bytes, not {_RATE.size}")
    item = RateItem(code, *_RATE.unpack(body))
    _check_modes(item)
    return item


def _check_modes(item: RateItem) -> None:
    if item.current_mode not in LADDER or item.requested_mode not in LADDER:
        raise BlockError(f"no mode of the ladder in {item.current_mode} to {item.requested_mode}")
