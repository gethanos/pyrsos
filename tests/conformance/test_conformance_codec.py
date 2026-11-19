# SPDX-License-Identifier: AGPL-3.0-or-later
"""Codec conformance tests of spec 14.4, one test per catalogue ID (Guide 7.1).

Each test is a single test node, because CI gate 7 requires exactly one test
per ID; cases inside a test are checked in a loop and named in the message.
"""

import pytest

import pyrsos.codec.crc32c as crcmod
from pyrsos.codec import (
    Beacon,
    DecodeAction,
    DecodeContext,
    DecodeError,
    DiscoveryHeader,
    Frame,
    MaidenheadLocator,
    SessionHeader,
    SessionRequest,
    Tlv,
    append_crc,
    crc_ok,
    decode_callsign,
    decode_envelope,
    decode_frame,
    encode_envelope,
    encode_frame,
)
from pyrsos.codec.constants import CRC_SIZE
from pyrsos.codec.registry import FrameType
from tests.golden import by_id, ctx_sim, discovery_callsign_bytes, frame

CTX = ctx_sim()


def body_discarded_by(data: bytes) -> str:
    """The rule under which the full decoder (envelope and body) discards ``data``."""
    with pytest.raises(DecodeError) as exc:
        decode_frame(data, CTX)
    assert exc.value.action is DecodeAction.DISCARD
    return exc.value.rule


def resealed(data: bytes, payload: bytes) -> bytes:
    """Discovery ``data`` with its payload replaced, envelope unchanged, CRC valid."""
    raw = decode_envelope(data, CTX)
    return encode_envelope(raw.header, payload)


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
    # spec 5.4 steps 1 and 8, 14.4 C05.
    assert discarded_by(frame(by_id("X-SHORT-001"))) == "5.4/1"
    # Truncated payload (X-TRUNC-001): the envelope is valid, the body is cut.
    truncated = frame(by_id("X-TRUNC-001"))
    decode_envelope(truncated, CTX)
    assert body_discarded_by(truncated) == "5.4/8"
    probe = frame(by_id("V-LINK-PROBE-001"))
    probe_payload = bytes(decode_envelope(probe, CTX).payload)
    for n in range(len(probe_payload)):
        cut = encode_envelope(decode_envelope(probe, CTX).header, probe_payload[:n])
        assert body_discarded_by(cut) == "5.4/8", n
    # Trailing bytes (X-TRAILING-001) and truncation of the discovery bodies.
    trailing = frame(by_id("X-TRAILING-001"))
    decode_envelope(trailing, CTX)  # the envelope is valid; only the body is not
    assert body_discarded_by(trailing) == "5.4/8"
    for vid in ("V-SESSION-REJECT-001", "V-RESUME-001", "V-RESUME-ACK-001"):
        data = frame(by_id(vid))
        payload = bytes(decode_envelope(data, CTX).payload)
        for n in range(len(payload)):
            assert body_discarded_by(resealed(data, payload[:n])) == "5.4/8", (vid, n)
        assert body_discarded_by(resealed(data, payload + b"\x00")) == "5.4/8", vid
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


def beacon_with(*tlvs: bytes) -> bytes:
    """V-BEACON-001's envelope and fixed fields followed by ``tlvs``."""
    data = frame(by_id("V-BEACON-001"))
    fixed = bytes(decode_envelope(data, CTX).payload)[:7]
    return resealed(data, fixed + b"".join(tlvs))


LINK_TLV = bytes.fromhex("0203800101")  # Link profiles: 0x8001 v1


@pytest.mark.conformance("C07")
def test_C07_unknown_optional_tlv_skipped_unknown_critical_rejects() -> None:
    # spec 5.7 and 14.4 C07.
    optional = frame(by_id("V-TLV-OPTIONAL-001"))
    decoded = decode_frame(optional, CTX)
    assert isinstance(decoded.body, Beacon)
    assert decoded.body.tlvs[1] == Tlv(0x45, b"\xaa\xbb")  # skipped, kept for re-encoding
    assert encode_frame(decoded) == optional
    assert body_discarded_by(frame(by_id("X-TLV-CRIT-001"))) == "5.7"
    # Every unknown base type, optional and critical, in a BEACON.
    for base in [0x00, *range(0x04, 0x80)]:
        body = decode_frame(beacon_with(LINK_TLV, bytes([base, 1, 0xAA])), CTX).body
        assert isinstance(body, Beacon)
        assert body.tlvs[1] == Tlv(base, b"\xaa"), base
        assert body_discarded_by(beacon_with(LINK_TLV, bytes([0x80 | base, 0]))) == "5.7", base
    # A known type marked critical is understood, so it is accepted.
    known = decode_frame(beacon_with(bytes([0x82, 3, 0x80, 0x01, 1]), b"\x81\x04KM18"), CTX)
    assert isinstance(known.body, Beacon)
    assert known.body.tlvs[1] == MaidenheadLocator("KM18", critical=True)
    # Session TLVs of SESSION_REQUEST know no type in v1, not even 0x01-0x03.
    request = frame(by_id("V-SESSION-REQUEST-001"))
    payload = bytes(decode_envelope(request, CTX).payload)
    skipped = decode_frame(resealed(request, payload + b"\x01\x04KM18"), CTX)
    assert isinstance(skipped.body, SessionRequest)
    assert skipped.body.tlvs == (Tlv(0x01, b"KM18"),)
    assert body_discarded_by(resealed(request, payload + b"\x81\x00")) == "5.7"


@pytest.mark.conformance("C08")
def test_C08_tlvs_not_filling_payload_exactly_rejected() -> None:
    # spec 5.7 and 14.4 C08: a length past the end, or a type byte with no length.
    assert body_discarded_by(frame(by_id("X-TLV-OVERRUN-001"))) == "5.7"
    assert body_discarded_by(beacon_with(LINK_TLV, b"\x45")) == "5.7"
    assert body_discarded_by(beacon_with(LINK_TLV, b"\x45\x03\xaa\xbb")) == "5.7"
    assert body_discarded_by(beacon_with(b"\x02\x04\x80\x01\x01")) == "5.7"
    # Inside a per-channel parameter block: TLVs shorter or longer than the block.
    request = frame(by_id("V-SESSION-REQUEST-001"))
    payload = bytearray(decode_envelope(request, CTX).payload)
    assert payload[20:] == b"\x04\x10\x02\x10\x00"  # block length 4, TLV 0x10 of 2
    payload[22] = 0x03  # the TLV now claims one byte more than the block holds
    assert body_discarded_by(resealed(request, bytes(payload))) == "5.7"
    payload[22] = 0x01  # the TLV ends one byte before the block does
    assert body_discarded_by(resealed(request, bytes(payload))) == "5.7"


@pytest.mark.conformance("C09")
def test_C09_invalid_maidenhead_locator_rejects_beacon() -> None:
    # spec 5.7 and 14.4 C09.
    assert body_discarded_by(frame(by_id("X-LOCATOR-001"))) == "5.7"
    assert body_discarded_by(frame(by_id("X-LOCATOR-002"))) == "5.7"
    for bad in (b"KM1", b"KM18L", b"km18", b"SM18", b"KM18YA", b"KM18LAA0", b"KM18LA00ZA", b""):
        tlv = bytes([0x01, len(bad)]) + bad
        assert body_discarded_by(beacon_with(LINK_TLV, tlv)) == "5.7", bad
        assert body_discarded_by(beacon_with(LINK_TLV, b"\x81" + tlv[1:])) == "5.7", bad
    for good in ("KM18", "KM18LA", "KM18LA00", "KM18LA00XX"):
        tlv = bytes([0x01, len(good)]) + good.encode()
        body = decode_frame(beacon_with(LINK_TLV, tlv), CTX).body
        assert isinstance(body, Beacon)
        assert body.tlvs[1] == MaidenheadLocator(good)
    # The encoder never builds such a beacon.
    beacon = decode_frame(frame(by_id("V-BEACON-001")), CTX)
    assert isinstance(beacon.body, Beacon)
    bad_body = Beacon(
        0, beacon.body.capabilities, 1, 1, (*beacon.body.tlvs[:2], MaidenheadLocator("KZ18"))
    )
    with pytest.raises(ValueError, match="locator"):
        encode_frame(Frame(beacon.header, bad_body))
