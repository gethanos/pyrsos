# SPDX-License-Identifier: AGPL-3.0-or-later
"""Envelopes, flags and validation steps 1-6 of spec 5.4 (T1.3)."""

from typing import Any

import pytest

import pyrsos.codec.envelopes as envmod
from pyrsos.codec import (
    DecodeAction,
    DecodeContext,
    DecodeError,
    DiscoveryHeader,
    Header,
    SessionHeader,
    append_crc,
    decode_envelope,
    encode_envelope,
)
from pyrsos.codec.constants import CRC_SIZE
from pyrsos.codec.registry import FrameType
from tests.golden import by_id, ctx_sim, frame, vectors

CTX = ctx_sim()

# Invalid vectors the envelope rejects, and the rule that rejects each.
ENVELOPE_REJECTS = {
    "X-CRC-001": "5.4/2",
    "X-VERSION-001": "5.4/3",
    "X-TYPE-001": "5.4/4",
    "X-TYPE-ENVELOPE-001": "5.4/4",
    "X-FLAG-001": "5.4/5",
    "X-FLAG-002": "5.4/5",
    "X-FLAG-DISC-001": "5.4/5",
    "X-SHORT-001": "5.4/1",
    "X-CALLSIGN-LOWER-001": "4.1",
    "X-CALLSIGN-LONG-001": "4.1",
    "X-CALLSIGN-SLASH-001": "4.1",
    "X-CALLSIGN-EDGE-001": "4.1",
    "X-BROADCAST-001": "5.1",
}


def rule_of(data: bytes, ctx: DecodeContext = CTX) -> str:
    with pytest.raises(DecodeError) as exc:
        decode_envelope(data, ctx)
    assert exc.value.action is DecodeAction.DISCARD
    assert exc.value.error_code is None
    return exc.value.rule


def resealed(data: bytes, **changes: int) -> bytes:
    """``data`` with some bytes changed (offset=value) and a fresh CRC."""
    body = bytearray(data[:-CRC_SIZE])
    for key, value in changes.items():
        body[int(key.removeprefix("at"))] = value
    return append_crc(body)


def expected_header(v: dict[str, Any]) -> Header:
    f = v["fields"]
    ftype = FrameType[f["type"]]
    if v["envelope"] == "discovery":
        return DiscoveryHeader(ftype, f["sequence"], v["source"], v["destination"])
    return SessionHeader(
        ftype,
        int(v["session_id"], 16),
        f["sequence"],
        dir_responder=bool(f["flags"]["dir"]),
        poll=bool(f["flags"]["poll"]),
        packed=bool(f["flags"].get("packed", 0)),
    )


VALID = vectors()["frames_valid"]
INVALID = vectors()["frames_invalid"]


@pytest.mark.parametrize("v", VALID, ids=[v["id"] for v in VALID])
def test_valid_vector_decodes_to_its_header_and_payload(v: dict[str, Any]) -> None:
    raw = decode_envelope(frame(v), CTX)
    assert raw.header == expected_header(v)
    assert type(raw.header.type) is FrameType
    assert bytes(raw.payload) == bytes.fromhex(v["payload_hex"])


@pytest.mark.parametrize("v", VALID, ids=[v["id"] for v in VALID])
def test_valid_vector_is_encoded_byte_for_byte(v: dict[str, Any]) -> None:
    assert encode_envelope(expected_header(v), bytes.fromhex(v["payload_hex"])) == frame(v)


def test_every_frame_type_appears_in_the_valid_vectors() -> None:
    assert {FrameType[v["fields"]["type"]] for v in VALID} == set(FrameType)


@pytest.mark.parametrize("v", INVALID, ids=[v["id"] for v in INVALID])
def test_invalid_vector_is_rejected_by_the_right_rule_or_passes_to_the_body(
    v: dict[str, Any],
) -> None:
    if v["id"] in ENVELOPE_REJECTS:
        assert rule_of(frame(v)) == ENVELOPE_REJECTS[v["id"]]
    else:
        # Rejected by the body codecs (T1.4, T1.5) or the session layer, not here.
        decode_envelope(frame(v), CTX)


def test_payload_is_a_read_only_view_of_the_input() -> None:
    data = frame(by_id("V-BEACON-001"))
    raw = decode_envelope(data, CTX)
    assert raw.payload.readonly
    assert raw.payload.obj is data  # no copy before step 8


# Step 1: length bounds per envelope.


def _session(payload_len: int) -> bytes:
    return encode_envelope(
        SessionHeader(FrameType.DATAGRAM, 0x3A7C51E2, 0, False, False), b"\x01" * payload_len
    )


def _beacon(payload_len: int) -> bytes:
    return encode_envelope(
        DiscoveryHeader(FrameType.BEACON, 1, "SV1TEU", None), b"\x00" * payload_len
    )


def test_session_frame_bounds() -> None:
    assert len(_session(0)) == 13
    decode_envelope(_session(0), CTX)  # empty payload is the body codec's problem
    assert rule_of(_session(0)[:12]) == "5.4/1"
    decode_envelope(_session(CTX.mtu - 13), CTX)
    assert rule_of(_session(CTX.mtu - 12)) == "5.4/1"


def test_discovery_frame_bounds() -> None:
    overhead = 11 + len("SV1TEU")
    decode_envelope(_beacon(CTX.discovery_max - overhead), CTX)
    assert rule_of(_beacon(CTX.discovery_max - overhead + 1)) == "5.4/1"
    # A discovery frame may be shorter than the session MTU but not the discovery maximum.
    assert CTX.discovery_max < CTX.mtu


@pytest.mark.parametrize("n", [0, 1, 2, 10])
def test_too_short_for_any_envelope(n: int) -> None:
    data = bytes([0x01, 0x01]) + b"\x00" * 20
    assert rule_of(data[:n]) == "5.4/1"


def test_type_zero_takes_discovery_bounds() -> None:
    data = frame(by_id("X-TYPE-ENVELOPE-001"))
    assert rule_of(data, DecodeContext(mtu=256, discovery_max=len(data))) == "5.4/4"
    assert rule_of(data, DecodeContext(mtu=256, discovery_max=len(data) - 1)) == "5.4/1"


# Steps 2-5.


def test_reserved_and_experimental_types_are_unknown() -> None:
    beacon = frame(by_id("V-BEACON-001"))
    probe = frame(by_id("V-LINK-PROBE-001"))
    for t in (0x07, 0x1F):
        assert rule_of(resealed(beacon, at1=t)) == "5.4/4"
    for t in (0x29, 0x2F, 0x35, 0x45, 0xEF, 0xF0, 0xFF):
        assert rule_of(resealed(probe, at1=t)) == "5.4/4"


def test_every_reserved_flag_bit_is_rejected() -> None:
    beacon = frame(by_id("V-BEACON-001"))
    probe = frame(by_id("V-LINK-PROBE-001"))
    for bit in range(8):
        assert rule_of(resealed(beacon, at2=1 << bit)) == "5.4/5"
    for bit in range(2, 8):
        assert rule_of(resealed(probe, at2=1 << bit)) == "5.4/5"
    record = frame(by_id("V-RECORD-SINGLE-IM-001"))
    for bit in range(3, 8):
        assert rule_of(resealed(record, at2=1 << bit)) == "5.4/5"


def test_only_record_data_may_be_packed() -> None:
    for name in ("V-RECORD-SINGLE-IM-001", "V-RECORD-FRAGMENT-001"):
        raw = decode_envelope(resealed(frame(by_id(name)), at2=0x04), CTX)
        assert isinstance(raw.header, SessionHeader) and raw.header.packed
        assert encode_envelope(raw.header, bytes(raw.payload))[2] == 0x04
    with pytest.raises(ValueError, match="carries no record"):
        encode_envelope(SessionHeader(FrameType.RECORD_ACK, 1, 0, False, False, True), b"")


@pytest.mark.parametrize(
    ("flags", "dir_responder", "poll"),
    [(0, False, False), (1, True, False), (2, False, True), (3, True, True)],
)
def test_session_flags(flags: int, dir_responder: bool, poll: bool) -> None:
    raw = decode_envelope(resealed(frame(by_id("V-LINK-PROBE-001")), at2=flags), CTX)
    assert isinstance(raw.header, SessionHeader)
    assert (raw.header.dir_responder, raw.header.poll) == (dir_responder, poll)
    assert encode_envelope(raw.header, bytes(raw.payload))[2] == flags


# The order of spec 5.4: each frame breaks two rules; the earlier step decides.


def test_validation_order() -> None:
    probe = frame(by_id("V-LINK-PROBE-001"))
    beacon = frame(by_id("V-BEACON-001"))
    bad_crc = probe[:-1] + bytes([probe[-1] ^ 1])
    # 1 before 2: an oversized frame is rejected on length, whatever its CRC.
    assert rule_of(bad_crc + b"\x00" * CTX.mtu) == "5.4/1"
    # 2 before 3, 4, 5.
    assert rule_of(bytes([0x02, 0x2F, 0xFF]) + bad_crc[3:]) == "5.4/2"
    # 3 before 4 and 5.
    assert rule_of(resealed(probe, at0=0x02, at1=0x2F, at2=0xFF)) == "5.4/3"
    # 4 before 5.
    assert rule_of(resealed(probe, at1=0x2F, at2=0xFF)) == "5.4/4"
    # 5 before 6 (callsign).
    assert rule_of(resealed(beacon, at2=0x01, at7=ord("s"))) == "5.4/5"


def test_length_is_checked_before_the_crc_is_computed(monkeypatch: pytest.MonkeyPatch) -> None:
    def must_not_run(data: bytes) -> bool:
        raise AssertionError("CRC computed on a frame that fails step 1")

    monkeypatch.setattr(envmod, "crc_ok", must_not_run)
    assert rule_of(b"\x01\x20" + b"\x00" * 1_000_000) == "5.4/1"


# Step 6, discovery: callsign lengths and representation, broadcast.


def test_callsign_lengths_running_into_the_crc() -> None:
    beacon = frame(by_id("V-BEACON-001"))
    # Source length 12 on a frame whose payload ends right after "SV1TEU": the
    # callsigns would overlap the CRC.
    short = encode_envelope(DiscoveryHeader(FrameType.BEACON, 1, "SV1TEU", None), b"")
    assert rule_of(resealed(short, at5=12)) == "5.4/6"
    assert rule_of(resealed(beacon, at5=0)) == "4.1"
    assert rule_of(resealed(beacon, at5=13)) == "4.1"


def test_destination_length_rules() -> None:
    req = frame(by_id("V-SESSION-REQUEST-001"))
    assert rule_of(resealed(req, at6=13)) == "4.1"
    assert rule_of(resealed(req, at6=0)) == "5.1"  # broadcast SESSION_REQUEST


def test_destination_callsign_is_validated() -> None:
    req = frame(by_id("V-SESSION-REQUEST-001"))
    dst_at = 7 + req[5]
    assert rule_of(resealed(req, **{f"at{dst_at}": ord("/")})) == "4.1"


def test_beacon_with_a_destination_is_accepted() -> None:
    # spec 5.1 restricts broadcast to BEACON; no rule forbids a directed BEACON
    # (decision 0007), so the envelope accepts it and round-trips it.
    h = DiscoveryHeader(FrameType.BEACON, 5, "SV1TEU", "QD1ABC")
    raw = decode_envelope(encode_envelope(h, b"\x00"), CTX)
    assert raw.header == h


# Encoder refuses headers that could not be decoded back.


@pytest.mark.parametrize(
    "header",
    [
        DiscoveryHeader(FrameType.LINK_PROBE, 1, "SV1TEU", "QD1ABC"),  # session type
        DiscoveryHeader(0x07, 1, "SV1TEU", "QD1ABC"),  # reserved
        DiscoveryHeader(FrameType.SESSION_REQUEST, 1, "SV1TEU", None),  # broadcast
        DiscoveryHeader(FrameType.BEACON, 65536, "SV1TEU", None),
        DiscoveryHeader(FrameType.BEACON, -1, "SV1TEU", None),
        DiscoveryHeader(FrameType.BEACON, 1, "sv1teu", None),
        DiscoveryHeader(FrameType.BEACON, 1, "SV1TEU", ""),
        SessionHeader(FrameType.BEACON, 1, 0, False, False),  # discovery type
        SessionHeader(0xF0, 1, 0, False, False),  # experimental
        SessionHeader(FrameType.DATAGRAM, 1 << 32, 0, False, False),
        SessionHeader(FrameType.DATAGRAM, -1, 0, False, False),
        SessionHeader(FrameType.DATAGRAM, 1, 65536, False, False),
    ],
    ids=repr,
)
def test_encoder_refuses_invalid_headers(header: Header) -> None:
    with pytest.raises(ValueError, match="spec"):
        encode_envelope(header, b"")
