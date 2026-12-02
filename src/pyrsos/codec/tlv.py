# SPDX-License-Identifier: AGPL-3.0-or-later
"""TLV extensions (spec 5.7): structure, the BEACON TLVs and plain TLV lists.

A TLV list is checked in two passes: ``split_tlvs`` walks the type and length
bytes and proves the TLVs fill the payload exactly, without copying anything;
only then are values decoded. Which base types are known depends on where the
list sits (spec 5.7 "Allowed in"; decision 0009):

- BEACON knows the Maidenhead locator, Link profiles and Application profiles.
- Session TLVs of SESSION_REQUEST and SESSION_ACCEPT know none in v1.
- Per-channel parameter blocks pass application-profile parameters
  (0x10-0x3F) through unchanged; the channel's application profile decides
  about them, critical or not.

Any other base type is unknown where it appears: an optional one is kept as a
``Tlv`` so the frame re-encodes byte for byte, and a critical one rejects the
frame. A known TLV with an invalid value rejects the frame whether or not it
is marked critical (C09).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TypeAlias

from pyrsos.codec.constants import (
    LOCATOR_FIELD_MAX,
    LOCATOR_LENGTHS,
    LOCATOR_SUBSQUARE_MAX,
    TLV_BASE_MASK,
    TLV_CRITICAL,
    TLV_HEADER_SIZE,
    TLV_MAX_VALUE_LEN,
)
from pyrsos.codec.interface import DecodeAction, DecodeError, ProfileRef
from pyrsos.codec.registry import TLV_APP_PARAMETER_MAX, TLV_APP_PARAMETER_MIN, TlvType

RULE = "5.7"  # DecodeError.rule for every TLV rejection
_PROFILE_REF_SIZE = 3  # spec 5.7: profile ID (2), version (1)


@dataclass(frozen=True, slots=True)
class Tlv:
    """A TLV kept as it was on the wire: an unknown optional TLV, or an
    application-profile parameter that only the channel's profile can read."""

    type: int  # the whole type byte; bit 7 marks a critical TLV
    value: bytes

    @property
    def critical(self) -> bool:
        return bool(self.type & TLV_CRITICAL)

    @property
    def base(self) -> int:
        return self.type & TLV_BASE_MASK


@dataclass(frozen=True, slots=True)
class MaidenheadLocator:
    """BEACON TLV 0x01 (spec 5.7)."""

    locator: str
    critical: bool = False


@dataclass(frozen=True, slots=True)
class LinkProfiles:
    """BEACON TLV 0x02, mandatory in every BEACON (spec 5.7, 6.1)."""

    profiles: tuple[ProfileRef, ...]
    critical: bool = False


@dataclass(frozen=True, slots=True)
class ApplicationProfiles:
    """BEACON TLV 0x03 (spec 5.7)."""

    profiles: tuple[ProfileRef, ...]
    critical: bool = False


BeaconTlv: TypeAlias = MaidenheadLocator | LinkProfiles | ApplicationProfiles | Tlv


def _reject() -> DecodeError:
    # TLVs appear only in discovery frames and in the channel setup frames;
    # a malformed TLV list is a silent discard (spec 5.4 step 8, 8.6).
    return DecodeError(RULE, DecodeAction.DISCARD)


# ---------------------------------------------------------------- structure


def split_tlvs(view: memoryview) -> list[tuple[int, memoryview]]:
    """(type byte, value view) of every TLV in ``view``, which they must fill exactly.

    Raises DecodeError("5.7") when a type byte has no length byte or a length
    runs past the end (C08). Nothing is copied: the values are views.
    """
    out: list[tuple[int, memoryview]] = []
    pos, end = 0, len(view)
    while pos < end:
        if end - pos < TLV_HEADER_SIZE:
            raise _reject()
        start = pos + TLV_HEADER_SIZE
        stop = start + view[pos + 1]
        if stop > end:
            raise _reject()
        out.append((view[pos], view[start:stop]))
        pos = stop
    return out


def encode_tlv(type_byte: int, value: bytes) -> bytes:
    """Type, length and value; raises ValueError when either does not fit a byte."""
    if not 0 <= type_byte <= 0xFF:
        raise ValueError(f"TLV type {type_byte} outside one byte (spec 5.7)")
    if len(value) > TLV_MAX_VALUE_LEN:
        raise ValueError(f"TLV value of {len(value)} bytes exceeds {TLV_MAX_VALUE_LEN} (spec 5.7)")
    return bytes([type_byte, len(value)]) + value


# ------------------------------------------------------------------ locator


def _in_pair(text: str, i: int, letter_max: str | None) -> bool:
    pair = text[i : i + 2]
    if letter_max is None:
        return all("0" <= ch <= "9" for ch in pair)
    return all("A" <= ch <= letter_max for ch in pair)


def valid_locator(text: str) -> bool:
    """True for a Maidenhead locator the wire allows (spec 5.7).

    4, 6, 8 or 10 uppercase characters: field A-R, square 0-9, subsquare A-X,
    then alternating 0-9 and A-X.
    """
    if len(text) not in LOCATOR_LENGTHS:
        return False
    limits = [LOCATOR_FIELD_MAX, None, LOCATOR_SUBSQUARE_MAX, None, LOCATOR_SUBSQUARE_MAX]
    return all(_in_pair(text, 2 * k, limits[k]) for k in range(len(text) // 2))


# ----------------------------------------------------------- profile lists


def decode_profile_refs(view: memoryview) -> tuple[ProfileRef, ...]:
    """n x (profile ID 2, version 1); raises DecodeError("5.7") for a partial entry."""
    if len(view) % _PROFILE_REF_SIZE:
        raise _reject()
    return tuple(
        ProfileRef(int.from_bytes(view[i : i + 2], "big"), view[i + 2])
        for i in range(0, len(view), _PROFILE_REF_SIZE)
    )


def encode_profile_ref(ref: ProfileRef) -> bytes:
    """Profile ID (2) and version (1); raises ValueError outside 16 and 8 bits, and
    for ID 0x0000, which spec 5.8 reserves as invalid: a station never sends it.
    Decoding still accepts it, so the session layer can refuse it (decisions 0009,
    0081)."""
    if not 1 <= ref.profile_id <= 0xFFFF:
        raise ValueError(f"profile ID {ref.profile_id} is 0x0000 or outside 16 bits (spec 5.8)")
    if not 0 <= ref.version <= 0xFF:
        raise ValueError(f"profile version {ref.version} outside 8 bits (spec 5.8)")
    return ref.profile_id.to_bytes(2, "big") + bytes([ref.version])


# ------------------------------------------------------------- BEACON TLVs

_BEACON_KNOWN = frozenset(
    {TlvType.MAIDENHEAD_LOCATOR, TlvType.LINK_PROFILES, TlvType.APPLICATION_PROFILES}
)


def _decode_beacon_tlv(type_byte: int, value: memoryview) -> BeaconTlv:
    base, critical = type_byte & TLV_BASE_MASK, bool(type_byte & TLV_CRITICAL)
    if base == TlvType.MAIDENHEAD_LOCATOR:
        # spec 5.7, C09: an invalid locator rejects the beacon, critical or not.
        try:
            text = bytes(value).decode("ascii")
        except UnicodeDecodeError:
            raise _reject() from None
        if not valid_locator(text):
            raise _reject()
        return MaidenheadLocator(text, critical)
    if base == TlvType.LINK_PROFILES:
        return LinkProfiles(decode_profile_refs(value), critical)
    if base == TlvType.APPLICATION_PROFILES:
        return ApplicationProfiles(decode_profile_refs(value), critical)
    if critical:
        raise _reject()  # spec 5.7, C07: unknown critical TLV rejects the frame
    return Tlv(type_byte, bytes(value))  # spec 5.7, C07: unknown optional TLV is skipped


def decode_beacon_tlvs(view: memoryview) -> tuple[BeaconTlv, ...]:
    """The TLVs that end a BEACON, in wire order (spec 5.7, 6.1)."""
    return tuple(_decode_beacon_tlv(t, v) for t, v in split_tlvs(view))


def _critical_bit(critical: bool) -> int:
    return TLV_CRITICAL if critical else 0


def encode_beacon_tlvs(tlvs: Iterable[BeaconTlv]) -> bytes:
    """Encoded BEACON TLVs; raises ValueError for anything the decoder would reject
    or read back differently (a raw ``Tlv`` for a known type, an unknown critical
    TLV, an invalid locator)."""
    out = bytearray()
    for tlv in tlvs:
        if isinstance(tlv, MaidenheadLocator):
            if not valid_locator(tlv.locator):
                raise ValueError(f"invalid Maidenhead locator {tlv.locator!r} (spec 5.7)")
            type_byte = TlvType.MAIDENHEAD_LOCATOR | _critical_bit(tlv.critical)
            out += encode_tlv(type_byte, tlv.locator.encode("ascii"))
        elif isinstance(tlv, LinkProfiles | ApplicationProfiles):
            base = (
                TlvType.LINK_PROFILES
                if isinstance(tlv, LinkProfiles)
                else TlvType.APPLICATION_PROFILES
            )
            value = b"".join(encode_profile_ref(p) for p in tlv.profiles)
            out += encode_tlv(base | _critical_bit(tlv.critical), value)
        else:
            if tlv.base in _BEACON_KNOWN:
                raise ValueError(f"TLV 0x{tlv.type:02X} has a typed class in BEACON (spec 5.7)")
            if tlv.critical:
                raise ValueError(f"unknown critical TLV 0x{tlv.type:02X} (spec 5.7)")
            out += encode_tlv(tlv.type, tlv.value)
    return bytes(out)


# --------------------------------------------- session TLVs, channel params


def is_app_parameter(base: int) -> bool:
    """spec 5.7: base types 0x10-0x3F belong to the channel's application profile."""
    return TLV_APP_PARAMETER_MIN <= base <= TLV_APP_PARAMETER_MAX


def _never(base: int) -> bool:
    return False


def decode_plain_tlvs(
    view: memoryview, passthrough: Callable[[int], bool] = _never
) -> tuple[Tlv, ...]:
    """A TLV list whose TLVs stay raw: session TLVs (no ``passthrough``: none are
    defined in v1) or a parameter block (``passthrough=is_app_parameter``).

    A critical TLV whose base type is not passed through rejects the frame.
    """
    out = []
    for type_byte, value in split_tlvs(view):
        if type_byte & TLV_CRITICAL and not passthrough(type_byte & TLV_BASE_MASK):
            raise _reject()  # spec 5.7, C07
        out.append((type_byte, value))
    return tuple(Tlv(t, bytes(v)) for t, v in out)


def encode_plain_tlvs(tlvs: Iterable[Tlv], passthrough: Callable[[int], bool] = _never) -> bytes:
    """Encoded raw TLVs; raises ValueError for a critical one the decoder would reject."""
    out = bytearray()
    for tlv in tlvs:
        if tlv.critical and not passthrough(tlv.base):
            raise ValueError(f"unknown critical TLV 0x{tlv.type:02X} (spec 5.7)")
        out += encode_tlv(tlv.type, tlv.value)
    return bytes(out)
