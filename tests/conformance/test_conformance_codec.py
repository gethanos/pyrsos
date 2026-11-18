# SPDX-License-Identifier: AGPL-3.0-or-later
"""Codec conformance tests of spec 14.4, one test per catalogue ID (Guide 7.1).

Each test is a single test node, because CI gate 7 requires exactly one test
per ID; cases inside a test are checked in a loop and named in the message.
"""

import pytest

import pyrsos.codec.crc32c as crcmod
from pyrsos.codec import (
    DecodeAction,
    DecodeContext,
    DecodeError,
    DiscoveryHeader,
    SessionHeader,
    append_crc,
    crc_ok,
    decode_callsign,
    decode_envelope,
    encode_envelope,
)
from pyrsos.codec.constants import CRC_SIZE
from pyrsos.codec.registry import FrameType
from tests.golden import by_id, ctx_sim, discovery_callsign_bytes, frame

CTX = ctx_sim()


def discarded_by(data: bytes, ctx: DecodeContext = CTX) -> str:
    """The rule that discards ``data``; fails if it is accepted or answered with ERROR."""
    with pytest.raises(DecodeError) as exc:
        decode_envelope(data, ctx)
    assert exc.value.action is DecodeAction.DISCARD
    return exc.value.rule


def with_byte(data: bytes, offset: int, value: int) -> bytes:
    """``data`` with one byte replaced and a valid CRC, so only that byte is wrong."""
    body = bytearray(data[:-CRC_SIZE])
    body[offset] = value
    return append_crc(body)


@pytest.mark.conformance("C01")
def test_C01_crc_check_value() -> None:
    # spec 4.3 / 14.4 C01: CRC-32C of ASCII "123456789" is 0xE3069283, on every path.
    data = b"123456789"
    assert crcmod.crc32c(data) == 0xE3069283
    assert crcmod.crc32c_python(data) == 0xE3069283
    accel = crcmod.load_accelerator()
    if accel is not None:
        assert accel(data, 0) == 0xE3069283


# spec 14.4 C06: length 0 or 13, "//", leading "/", lowercase. Each list entry is
# (case, callsign bytes); the X-CALLSIGN vectors add the normative frames.
C06_CASES = [
    ("length 0", b""),
    ("length 13", b"SV1TEUABCDEFG"),
    ("double slash", b"SV1TEU//P"),
    ("leading slash", b"/SV1TEU"),
    ("trailing slash", b"SV1TEU/"),
    ("lowercase", b"sv1teu"),
]
C06_VECTORS = [
    "X-CALLSIGN-LOWER-001",
    "X-CALLSIGN-LONG-001",
    "X-CALLSIGN-SLASH-001",
    "X-CALLSIGN-EDGE-001",
]


@pytest.mark.conformance("C06")
def test_C06_invalid_callsigns_rejected() -> None:
    cases = list(C06_CASES)
    for vid in C06_VECTORS:
        data = frame(by_id(vid))
        # The vector is otherwise intact: only the callsign can be the reason.
        assert crc_ok(data), vid
        src, _dst = discovery_callsign_bytes(data)
        cases.append((vid, src))
    for name, raw in cases:
        with pytest.raises(DecodeError) as exc:
            decode_callsign(raw)
        assert exc.value.rule == "4.1", name
        assert exc.value.action is DecodeAction.DISCARD, name
    # The same vectors through the envelope decoder (spec 5.4 step 6).
    for vid in C06_VECTORS:
        assert discarded_by(frame(by_id(vid))) == "4.1", vid


@pytest.mark.conformance("C03")
def test_C03_bad_crc_unknown_version_unknown_type_discarded() -> None:
    # spec 5.4 steps 2-4 and 14.4 C03.
    assert discarded_by(frame(by_id("X-CRC-001"))) == "5.4/2"
    assert discarded_by(frame(by_id("X-VERSION-001"))) == "5.4/3"
    assert discarded_by(frame(by_id("X-TYPE-001"))) == "5.4/4"
    assert discarded_by(frame(by_id("X-TYPE-ENVELOPE-001"))) == "5.4/4"
    beacon = frame(by_id("V-BEACON-001"))
    probe = frame(by_id("V-LINK-PROBE-001"))
    for version in (0x00, 0x02, 0xFF):
        assert discarded_by(with_byte(probe, 0, version)) == "5.4/3", version
    for t in (0x07, 0x1F):  # reserved discovery types
        assert discarded_by(with_byte(beacon, 1, t)) == "5.4/4", t
    for t in (0x29, 0x35, 0x45, 0xF0, 0xFF):  # reserved and experimental session types
        assert discarded_by(with_byte(probe, 1, t)) == "5.4/4", t
    for i in range(len(probe) * 8):  # any single-bit error
        damaged = bytearray(probe)
        damaged[i // 8] ^= 1 << (i % 8)
        assert discarded_by(bytes(damaged)) in ("5.4/1", "5.4/2"), i


@pytest.mark.conformance("C04")
def test_C04_reserved_flag_set_discarded() -> None:
    # spec 5.3, 5.4 step 5 and 14.4 C04: every reserved bit of both envelopes.
    assert discarded_by(frame(by_id("X-FLAG-001"))) == "5.4/5"
    assert discarded_by(frame(by_id("X-FLAG-DISC-001"))) == "5.4/5"
    beacon = frame(by_id("V-BEACON-001"))
    probe = frame(by_id("V-LINK-PROBE-001"))
    for bit in range(8):
        assert discarded_by(with_byte(beacon, 2, 1 << bit)) == "5.4/5", bit
    for bit in range(2, 8):
        assert discarded_by(with_byte(probe, 2, 1 << bit)) == "5.4/5", bit


@pytest.mark.conformance("C05")
def test_C05_truncated_trailing_above_mtu_rejected_before_allocation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # spec 5.4 step 1 and 14.4 C05, envelope part. The payload cases (X-TRUNC-001,
    # X-TRAILING-001) are added here with the body codecs in T1.4 and T1.5.
    assert discarded_by(frame(by_id("X-SHORT-001"))) == "5.4/1"
    header = SessionHeader(FrameType.DATAGRAM, 0x3A7C51E2, 0, False, False)
    at_mtu = encode_envelope(header, b"\x01" * (CTX.mtu - 13))
    decode_envelope(at_mtu, CTX)
    assert discarded_by(encode_envelope(header, b"\x01" * (CTX.mtu - 12))) == "5.4/1"
    assert discarded_by(at_mtu, DecodeContext(mtu=CTX.mtu - 1, discovery_max=128)) == "5.4/1"
    beacon = frame(by_id("V-BEACON-001"))
    assert discarded_by(beacon, DecodeContext(mtu=256, discovery_max=len(beacon) - 1)) == "5.4/1"
    # Callsign lengths that run past the frame (into the CRC): rejected before
    # any callsign is read.
    bare = encode_envelope(DiscoveryHeader(FrameType.BEACON, 1, "SV1TEU", None), b"")
    assert discarded_by(with_byte(bare, 5, 12)) == "5.4/6"

    # "Before allocation": an oversized frame is rejected on its length alone,
    # before the CRC is computed, and an accepted payload is a view, not a copy.
    def must_not_run(data: bytes) -> bool:
        raise AssertionError("CRC computed for a frame that fails step 1")

    monkeypatch.setattr("pyrsos.codec.envelopes.crc_ok", must_not_run)
    assert discarded_by(b"\x01\x20" + bytes(10_000_000)) == "5.4/1"
    monkeypatch.undo()
    raw = decode_envelope(at_mtu, CTX)
    assert raw.payload.obj is at_mtu
