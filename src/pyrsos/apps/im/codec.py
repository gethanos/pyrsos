# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pyrsos-IM records and channel parameters (spec 10.1 to 10.3, step 1; T5.1).

A Pyrsos-IM record is one IM type byte and a type-specific body. Version 1
defines MESSAGE (0x01): an 8-byte message UID, a 4-byte creation time in UTC
Unix seconds (0 = unknown) and the text, strict UTF-8, 1 to the receiver's
maximum text length in bytes. The text is never altered: no normalization,
no trimming; display is a UI concern (10.3).

The transport API carries channel parameters as (type, value) pairs; this
module reads and writes the one Pyrsos-IM defines, TLV 0x10, the largest text
a station will receive (10.1).
"""

from __future__ import annotations

import enum
import secrets
from collections.abc import Callable, Iterable
from dataclasses import dataclass

MAX_TEXT_DEFAULT = 4096  # spec 10.1: when the peer sent no parameter
MAX_TEXT_LIMIT = 4096  # spec 10.1: the parameter's range is 1 to 4096
MAX_TEXT_PARAM = 0x10  # spec 10.1: channel parameter TLV type
UID_BITS = 64
_FIXED = 1 + 8 + 4  # type, UID, created


class ImType(enum.IntEnum):
    """Spec 10.2: 0x02 (read receipt) and up are reserved."""

    MESSAGE = 0x01


class ImReject(enum.IntEnum):
    """Spec 10.3: the reject reasons of the application range."""

    INVALID_UTF8 = 0x10
    UNKNOWN_TYPE = 0x11
    TEXT_TOO_LONG = 0x12
    EMPTY_TEXT = 0x13
    STORAGE_FAILURE = 0x93  # bit 7: retryable


class ImRecordError(ValueError):
    """A received record the receiver must reject, with the reason to report."""

    def __init__(self, reason: ImReject, detail: str) -> None:
        super().__init__(f"{detail} (reject {reason.value:#04x})")
        self.reason = reason


@dataclass(frozen=True, slots=True)
class Message:
    """A Pyrsos-IM MESSAGE (spec 10.2)."""

    uid: int  # 64 random bits, fixed for the life of the message
    created: int  # UTC Unix seconds; 0 = unknown
    text: str

    def __post_init__(self) -> None:
        if not 0 <= self.uid < 1 << UID_BITS:
            raise ValueError("message UID must fit 64 bits")
        if not 0 <= self.created < 1 << 32:
            raise ValueError("created must fit 32 bits")


def new_uid(randbits: Callable[[int], int] = secrets.randbits) -> int:
    """A fresh message UID: 64 bits from a cryptographically secure generator
    (spec 10.2). Simulations may pass a seeded source for reproducible runs."""
    return randbits(UID_BITS)


def encode_message(message: Message, max_text: int = MAX_TEXT_DEFAULT) -> bytes:
    """The record for ``message``. ``max_text`` is the peer's maximum text
    length; a sender MUST NOT send longer text (spec 10.1)."""
    text = message.text.encode("utf-8")  # a str always encodes; surrogates raise
    if not text:
        raise ValueError("a MESSAGE needs at least one byte of text")
    if len(text) > max_text:
        raise ValueError(f"text of {len(text)} bytes exceeds the peer's maximum of {max_text}")
    return (
        bytes([ImType.MESSAGE])
        + message.uid.to_bytes(8, "big")
        + message.created.to_bytes(4, "big")
        + text
    )


def decode_record(record: bytes, max_text: int = MAX_TEXT_DEFAULT) -> Message:
    """Validates a complete record as spec 10.3 step 1 asks: type, length and
    strict UTF-8 (no overlong forms, no surrogates). ``max_text`` is this
    station's own maximum. Raises ImRecordError with the reason to report."""
    if not record or record[0] != ImType.MESSAGE:
        kind = f"{record[0]:#04x}" if record else "none"
        raise ImRecordError(ImReject.UNKNOWN_TYPE, f"IM type {kind}")
    if len(record) < _FIXED:
        # Shorter than the fixed fields: not a MESSAGE of this version.
        raise ImRecordError(ImReject.UNKNOWN_TYPE, "MESSAGE shorter than its fixed fields")
    text = record[_FIXED:]
    if not text:
        raise ImRecordError(ImReject.EMPTY_TEXT, "empty text")
    if len(text) > max_text:
        raise ImRecordError(ImReject.TEXT_TOO_LONG, f"text of {len(text)} bytes")
    try:
        decoded = text.decode("utf-8", "strict")  # Python's codec refuses overlong and surrogates
    except UnicodeDecodeError as exc:
        raise ImRecordError(ImReject.INVALID_UTF8, f"invalid UTF-8 at byte {exc.start}") from None
    uid = int.from_bytes(record[1:9], "big")
    created = int.from_bytes(record[9:13], "big")
    return Message(uid, created, decoded)


# ------------------------------------------------------- channel parameters


def max_text_param(max_text: int = MAX_TEXT_DEFAULT) -> tuple[int, bytes]:
    """This station's maximum text length as a channel parameter (spec 10.1)."""
    if not 1 <= max_text <= MAX_TEXT_LIMIT:
        raise ValueError(f"maximum text length {max_text} is outside 1 to {MAX_TEXT_LIMIT}")
    return MAX_TEXT_PARAM, max_text.to_bytes(2, "big")


def peer_max_text(params: Iterable[tuple[int, bytes]]) -> int:
    """The peer's maximum text length from its channel parameters, 4096 when
    absent (spec 10.1). A malformed or out-of-range value is a fault in the
    peer's channel parameters: ValueError, and the channel should be refused."""
    for kind, value in params:
        if kind & 0x7F != MAX_TEXT_PARAM:
            continue
        if len(value) != 2:
            raise ValueError("maximum text length parameter is not 2 bytes")
        max_text = int.from_bytes(value, "big")
        if not 1 <= max_text <= MAX_TEXT_LIMIT:
            raise ValueError(
                f"peer maximum text length {max_text} is outside 1 to {MAX_TEXT_LIMIT}"
            )
        return max_text
    return MAX_TEXT_DEFAULT
