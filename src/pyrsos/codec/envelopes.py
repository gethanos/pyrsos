# SPDX-License-Identifier: AGPL-3.0-or-later
"""Discovery and session envelopes (spec 5.1 to 5.3) and validation steps 1-6 (spec 5.4).

``decode_envelope`` performs the stateless part of steps 1 to 6 and returns the
header with a read-only view of the payload; nothing is copied before the checks
pass. The rest of the spec 5.4 order belongs to callers that hold state
(decision 0007):

- the transport checks negotiation (step 4), the destination against its own
  callsign and the Session ID and DIR (step 6), then anti-replay (step 7);
- the frame-body codecs parse the payload with exact lengths (step 8).

Every rejection is ``DecodeError(rule, DecodeAction.DISCARD)``: the spec 5.4
envelope checks discard silently, and ERROR is only ever sent for step 8 (spec 8.6).
"""

from __future__ import annotations

from dataclasses import dataclass

from pyrsos.codec.callsign import decode_callsign, encode_callsign, valid_callsign_length
from pyrsos.codec.constants import (
    BROADCAST_DESTINATION_LEN,
    CRC_SIZE,
    DISCOVERY_FLAGS_DEFINED,
    DISCOVERY_HEADER_SIZE,
    DISCOVERY_OVERHEAD,
    DISCOVERY_TYPE_MAX,
    FLAG_DIR,
    FLAG_PACKED,
    FLAG_POLL,
    SEQUENCE_MODULUS,
    SESSION_FLAGS_DEFINED,
    SESSION_HEADER_SIZE,
    SESSION_ID_MODULUS,
    SESSION_OVERHEAD,
    WIRE_VERSION,
)
from pyrsos.codec.crc32c import append_crc, crc_ok
from pyrsos.codec.interface import (
    DecodeAction,
    DecodeContext,
    DecodeError,
    DiscoveryHeader,
    Header,
    SessionHeader,
)
from pyrsos.codec.registry import Envelope, FrameType

# Byte offsets of the envelope fields (spec 5.1, 5.2).
_VERSION = 0
_TYPE = 1
_FLAGS = 2
RECORD_DATA = (FrameType.RECORD_SINGLE, FrameType.RECORD_FRAGMENT)
_DISC_SEQUENCE = slice(3, 5)
_DISC_SOURCE_LEN = 5
_DISC_DEST_LEN = 6
_SESS_SESSION_ID = slice(3, 7)
_SESS_SEQUENCE = slice(7, 9)


@dataclass(frozen=True, slots=True)
class RawFrame:
    """A frame that passed the codec's envelope checks; its body is still unparsed.

    ``payload`` is a read-only view into the decoded bytes, so no payload memory is
    allocated before the remaining steps of spec 5.4 have run.
    """

    header: Header
    payload: memoryview


def _discard(rule: str) -> DecodeError:
    return DecodeError(rule, DecodeAction.DISCARD)


def decode_envelope(data: bytes, ctx: DecodeContext) -> RawFrame:
    """Steps 1-6 of spec 5.4, the parts that need no session or station state.

    ``data`` is exactly one frame as the link profile delimited it (spec 11.1).
    Raises DecodeError; ``rule`` is ``"5.4/<step>"``, ``"4.1"`` for a callsign or
    ``"5.1"`` for a broadcast that is not a BEACON.
    """
    n = len(data)
    # spec 5.4 step 1: the type byte picks the envelope and so its bounds. Type
    # 0x00 belongs to neither range (spec 5.5); it takes the discovery bounds and
    # is discarded in step 4. A corrupt type byte only changes which check
    # discards the frame, never whether it is discarded.
    if n <= _TYPE:
        raise _discard("5.4/1")
    discovery = data[_TYPE] <= DISCOVERY_TYPE_MAX
    if discovery:
        lo, hi = DISCOVERY_OVERHEAD, ctx.discovery_max
    else:
        lo, hi = SESSION_OVERHEAD, ctx.mtu
    if not lo <= n <= hi:
        raise _discard("5.4/1")

    # spec 5.4 step 2.
    if not crc_ok(data):
        raise _discard("5.4/2")

    # spec 5.4 step 3: unknown version, discard silently.
    if data[_VERSION] != WIRE_VERSION:
        raise _discard("5.4/3")

    # spec 5.4 step 4: known type in its envelope range. Experimental types
    # (0xF0-0xFF) are unknown to this codec. Whether a known type was negotiated
    # (QSY, DATAGRAM) needs the session and is checked by the transport.
    try:
        ftype = FrameType(data[_TYPE])
    except ValueError:
        raise _discard("5.4/4") from None

    # spec 5.3, 5.4 step 5: reserved flag bits must be zero.
    defined = DISCOVERY_FLAGS_DEFINED if discovery else SESSION_FLAGS_DEFINED
    flags = data[_FLAGS]
    if flags & ~defined or (flags & FLAG_PACKED and ftype not in RECORD_DATA):
        raise _discard("5.4/5")

    view = memoryview(data).toreadonly()
    end = n - CRC_SIZE
    if not discovery:
        # spec 5.4 step 6 for sessions (Session ID lookup, DIR) is the transport's.
        session_header = SessionHeader(
            type=ftype,
            session_id=int.from_bytes(data[_SESS_SESSION_ID], "big"),
            sequence=int.from_bytes(data[_SESS_SEQUENCE], "big"),
            dir_responder=bool(flags & FLAG_DIR),
            poll=bool(flags & FLAG_POLL),
            packed=bool(flags & FLAG_PACKED),
        )
        return RawFrame(session_header, view[SESSION_HEADER_SIZE:end])

    # spec 5.4 step 6, discovery: callsign lengths before any callsign is read.
    src_len, dst_len = data[_DISC_SOURCE_LEN], data[_DISC_DEST_LEN]
    if not valid_callsign_length(src_len):
        raise _discard("4.1")
    broadcast = dst_len == BROADCAST_DESTINATION_LEN
    if not broadcast and not valid_callsign_length(dst_len):
        raise _discard("4.1")
    src_end = DISCOVERY_HEADER_SIZE + src_len
    dst_end = src_end + dst_len
    if dst_end > end:
        raise _discard("5.4/6")  # callsigns run into the CRC
    # spec 5.1: broadcast is allowed only for BEACON.
    if broadcast and ftype is not FrameType.BEACON:
        raise _discard("5.1")
    discovery_header = DiscoveryHeader(
        type=ftype,
        sequence=int.from_bytes(data[_DISC_SEQUENCE], "big"),
        source=decode_callsign(view[DISCOVERY_HEADER_SIZE:src_end]),
        destination=None if broadcast else decode_callsign(view[src_end:dst_end]),
    )
    return RawFrame(discovery_header, view[dst_end:end])


def _frame_type(value: int, envelope: Envelope) -> FrameType:
    try:
        ftype = FrameType(value)
    except ValueError:
        raise ValueError(f"unknown frame type 0x{value:02X} (spec 5.5)") from None
    if ftype.envelope is not envelope:
        raise ValueError(f"{ftype.name} does not use the {envelope.value} envelope (spec 5.5)")
    return ftype


def _sequence(value: int) -> bytes:
    if not 0 <= value < SEQUENCE_MODULUS:
        raise ValueError(f"sequence {value} outside 0-65535 (spec 4.4)")
    return value.to_bytes(2, "big")


def encode_envelope(header: Header, payload: bytes) -> bytes:
    """The complete frame: envelope, ``payload`` and CRC (spec 5.1, 5.2, 4.3).

    Raises ValueError for a header that could not be decoded back: an unknown
    type or one from the other envelope, an out-of-range number, a non-canonical
    callsign, or a broadcast that is not a BEACON. Size limits (MTU, discovery
    maximum) are the sender's to respect; the encoder does not know the profile.
    """
    if isinstance(header, DiscoveryHeader):
        ftype = _frame_type(header.type, Envelope.DISCOVERY)
        source = encode_callsign(header.source)
        if header.destination is None:
            if ftype is not FrameType.BEACON:
                raise ValueError(f"{ftype.name} cannot be broadcast (spec 5.1)")
            destination = b""
        else:
            destination = encode_callsign(header.destination)
        head = (
            bytes([WIRE_VERSION, ftype, 0])  # spec 5.3: all discovery flags reserved
            + _sequence(header.sequence)
            + bytes([len(source), len(destination)])
            + source
            + destination
        )
    else:
        ftype = _frame_type(header.type, Envelope.SESSION)
        if not 0 <= header.session_id < SESSION_ID_MODULUS:
            raise ValueError(f"session ID {header.session_id} outside 32 bits (spec 4.2)")
        if header.packed and ftype not in RECORD_DATA:
            raise ValueError(f"{ftype.name} carries no record (spec 5.3)")
        flags = (
            (FLAG_DIR if header.dir_responder else 0)
            | (FLAG_POLL if header.poll else 0)
            | (FLAG_PACKED if header.packed else 0)
        )
        head = (
            bytes([WIRE_VERSION, ftype, flags])
            + header.session_id.to_bytes(4, "big")
            + _sequence(header.sequence)
        )
    return append_crc(head + payload)
