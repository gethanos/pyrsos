# SPDX-License-Identifier: AGPL-3.0-or-later
"""Callsigns on the wire (spec 4.1): representation, validation and ordering.

Only the wire representation is checked here. Whether a string is a plausible
amateur callsign under some national rule is a separate local policy (spec 4.1,
"Syntax policy") and never decides whether a frame is accepted.

Callsigns travel without their length byte in these functions, because the
discovery envelope carries both lengths before both callsigns (spec 5.1); the
envelope and frame codecs place the length bytes themselves.
"""

from __future__ import annotations

from pyrsos.codec.constants import CALLSIGN_ALPHABET, CALLSIGN_MAX_LEN, CALLSIGN_MIN_LEN
from pyrsos.codec.interface import DecodeAction, DecodeError

RULE = "4.1"  # DecodeError.rule for every callsign rejection


def valid_callsign_length(n: int) -> bool:
    """True for a callsign length byte the wire allows (spec 4.1: 1 to 12).

    Envelope decoders check the length bytes with this before reading the
    callsigns, so an invalid length never causes an allocation (spec 5.4).
    """
    return CALLSIGN_MIN_LEN <= n <= CALLSIGN_MAX_LEN


def is_canonical(callsign: str) -> bool:
    """True when ``callsign`` is a canonical callsign (spec 4.1)."""
    return (
        valid_callsign_length(len(callsign))
        and all(ch in CALLSIGN_ALPHABET for ch in callsign)  # uppercase ASCII only
        and not callsign.startswith("/")
        and not callsign.endswith("/")
        and "//" not in callsign
    )


def encode_callsign(callsign: str) -> bytes:
    """ASCII bytes of a canonical callsign, without the length byte.

    Raises ValueError for a non-canonical callsign: building a frame from one is
    a bug in the caller, never something to put on the air. The encoder does not
    uppercase or otherwise repair its input; canonical form is the caller's job.
    """
    if not is_canonical(callsign):
        raise ValueError(f"not a canonical callsign (spec 4.1): {callsign!r}")
    return callsign.encode("ascii")


def decode_callsign(raw: bytes | bytearray | memoryview) -> str:
    """The callsign in ``raw`` (no length byte); raises DecodeError when invalid.

    The action is a silent discard: callsigns are checked in validation step 6
    (spec 5.4) for discovery frames, and the vectors expect a plain discard for
    the session frames that carry one (DISCONNECT, CALLSIGN_ID).
    """
    try:
        text = bytes(raw).decode("ascii")
    except UnicodeDecodeError:
        raise DecodeError(RULE, DecodeAction.DISCARD) from None
    if not is_canonical(text):
        raise DecodeError(RULE, DecodeAction.DISCARD)
    return text


def callsign_key(callsign: str) -> bytes:
    """Sort key giving the spec 4.1 order: canonical ASCII bytes, left to right.

    Python compares bytes exactly as the spec requires, including "if one is a
    prefix of the other, the shorter is lower". Raises ValueError for a
    non-canonical callsign, because the order is defined only on canonical ones.
    """
    return encode_callsign(callsign)


def compare_callsigns(a: str, b: str) -> int:
    """-1, 0 or 1 as ``a`` is lower than, equal to or higher than ``b`` (spec 4.1)."""
    ka, kb = callsign_key(a), callsign_key(b)
    return (ka > kb) - (ka < kb)


def lower_callsign(a: str, b: str) -> str:
    """The lower of two callsigns (spec 4.1), as glare uses it (spec 6.7)."""
    return a if compare_callsigns(a, b) <= 0 else b
