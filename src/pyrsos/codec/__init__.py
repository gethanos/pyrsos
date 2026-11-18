# SPDX-License-Identifier: AGPL-3.0-or-later
"""Wire codecs: CRC-32C, callsigns, envelopes, frame bodies, TLVs (Guide 5)."""

from pyrsos.codec.callsign import (
    compare_callsigns,
    decode_callsign,
    encode_callsign,
    is_canonical,
    lower_callsign,
    valid_callsign_length,
)
from pyrsos.codec.clock import Clock
from pyrsos.codec.crc32c import append_crc, crc_ok
from pyrsos.codec.envelopes import RawFrame, decode_envelope, encode_envelope
from pyrsos.codec.interface import (
    Codec,
    DecodeAction,
    DecodeContext,
    DecodeError,
    DiscoveryHeader,
    Frame,
    Header,
    SessionHeader,
)

__all__ = [
    "Clock",
    "Codec",
    "DecodeAction",
    "DecodeContext",
    "DecodeError",
    "DiscoveryHeader",
    "Frame",
    "Header",
    "RawFrame",
    "SessionHeader",
    "append_crc",
    "compare_callsigns",
    "crc_ok",
    "decode_callsign",
    "decode_envelope",
    "encode_callsign",
    "encode_envelope",
    "is_canonical",
    "lower_callsign",
    "valid_callsign_length",
]
