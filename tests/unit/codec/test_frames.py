# SPDX-License-Identifier: AGPL-3.0-or-later
"""Discovery bodies, TLVs, codec API: spec 5.4 step 8, 5.7, 6.1, 6.3-6.5, 8.3 (T1.4)."""

import dataclasses
from typing import Any

import pytest

from pyrsos.codec import (
    ApplicationProfiles,
    Beacon,
    ChannelRequest,
    ChannelResult,
    Codec,
    DecodeAction,
    DecodeError,
    DiscoveryHeader,
    Frame,
    FrameCodec,
    LinkProfiles,
    MaidenheadLocator,
    ProfileRef,
    Resume,
    ResumeAck,
    SessionAccept,
    SessionReject,
    SessionRequest,
    Tlv,
    decode_body,
    decode_frame,
    encode_body,
    encode_envelope,
    encode_frame,
    valid_locator,
)
from pyrsos.codec.registry import Capability, FrameType, ResumeCause, ResumeStatus
from pyrsos.codec.tlv import decode_plain_tlvs, encode_tlv, is_app_parameter, split_tlvs
from pyrsos.link_api import ProfileRef as LinkApiProfileRef
from pyrsos.transport.api import ProfileRef as TransportProfileRef
from tests.golden import by_id, ctx_sim, discovery_expectation, frame, vectors

CTX = ctx_sim()
SIM = ProfileRef(0x8001, 1)
IM = ProfileRef(0x0001, 1)
IM_MAX_TEXT = Tlv(0x10, b"\x10\x00")

DISCOVERY_VECTORS = [v for v in vectors()["frames_valid"] if v["envelope"] == "discovery"]

# Invalid vectors that the body codecs reject (the envelope ones are in
# test_envelopes.py), with the rule each one is rejected under.
BODY_REJECTS = {
    "X-TRAILING-001": "5.4/8",
    "X-BEACON-NOLINK-001": "6.1",
    "X-BEACON-EMPTYLINK-001": "6.1",
    "X-BEACON-TTL0-001": "6.1",
    "X-TLV-CRIT-001": "5.7",
    "X-TLV-OVERRUN-001": "5.7",
    "X-LOCATOR-001": "5.7",
    "X-LOCATOR-002": "5.7",
    "X-REQUEST-ID-001": "6.3",
}

BEACON = Beacon(0, Capability.DATAGRAM, 3600, 1, (LinkProfiles((SIM,)),))
REQUEST = SessionRequest(
    1, 0x3A7C, Capability.DATAGRAM, 4096, 64, (SIM,), (ChannelRequest(IM, (IM_MAX_TEXT,)),), ()
)
ACCEPT = SessionAccept(
    1, 0x3A7C51E2, Capability.DATAGRAM, 4096, 64, SIM, (ChannelResult(0, (IM_MAX_TEXT,)),), ()
)
REJECT = SessionReject(1, 1, 120)
RESUME = Resume(0x3A7C51E2, ResumeCause.LINK_LOSS, 0)
RESUME_ACK = ResumeAck(0x3A7C51E2, ResumeStatus.RESUMED, 32)
BODIES = {
    FrameType.BEACON: BEACON,
    FrameType.SESSION_REQUEST: REQUEST,
    FrameType.SESSION_ACCEPT: ACCEPT,
    FrameType.SESSION_REJECT: REJECT,
    FrameType.RESUME: RESUME,
    FrameType.RESUME_ACK: RESUME_ACK,
}


def header(ftype: FrameType) -> DiscoveryHeader:
    if ftype is FrameType.BEACON:
        return DiscoveryHeader(ftype, 1, "SV1TEU", None)
    return DiscoveryHeader(ftype, 1, "SV1TEU", "QD1ABC")


def frame_of(body: Any) -> bytes:
    ftype = next(t for t, b in BODIES.items() if type(b) is type(body))
    return encode_frame(Frame(header(ftype), body))


def roundtrip(body: Any) -> Any:
    data = frame_of(body)
    decoded = decode_frame(data, CTX)
    assert encode_frame(decoded) == data
    return decoded.body


def rule_of(payload: bytes, ftype: FrameType) -> str:
    """Rule under which a frame with ``payload`` (and a valid envelope) is rejected."""
    with pytest.raises(DecodeError) as exc:
        decode_frame(encode_envelope(header(ftype), payload), CTX)
    assert exc.value.action is DecodeAction.DISCARD  # discovery frames never get ERROR
    assert exc.value.error_code is None
    return exc.value.rule


def payload_of(body: Any) -> bytes:
    ftype = next(t for t, b in BODIES.items() if type(b) is type(body))
    return encode_body(ftype, body)


# ------------------------------------------------------------------ vectors


@pytest.mark.parametrize("vector", DISCOVERY_VECTORS, ids=lambda v: v["id"])
def test_discovery_vector_decodes_to_its_fields_and_reencodes(vector: dict[str, Any]) -> None:
    data = frame(vector)
    decoded = decode_frame(data, CTX)
    assert (decoded.header, decoded.body) == discovery_expectation(vector)
    assert encode_body(decoded.header.type, decoded.body).hex().upper() == vector["payload_hex"]
    assert encode_frame(decoded) == data


def test_every_discovery_frame_type_has_a_valid_vector() -> None:
    types = {FrameType[v["fields"]["type"]] for v in DISCOVERY_VECTORS}
    assert types == set(BODIES)


@pytest.mark.parametrize(("vid", "rule"), sorted(BODY_REJECTS.items()))
def test_invalid_discovery_vector_rejected_by_its_rule(vid: str, rule: str) -> None:
    vector = by_id(vid)
    assert vector["expected"] == "discard"
    with pytest.raises(DecodeError) as exc:
        decode_frame(frame(vector), CTX)
    assert (exc.value.rule, exc.value.action) == (rule, DecodeAction.DISCARD)
    assert vector["spec_rule"].replace(" step ", "/") == rule


def test_accept_with_zero_responder_half_decodes_for_the_initiator_to_fail() -> None:
    # X-SESSION-HALF-001 expects "initiator fails setup", not a discard: the
    # codec decodes it and the initiator machine (T3.1) checks the halves (spec 6.4).
    vector = by_id("X-SESSION-HALF-001")
    assert vector["expected"] == "initiator fails setup"
    decoded = decode_frame(frame(vector), CTX)
    assert isinstance(decoded.body, SessionAccept)
    assert decoded.body.session_id == 0x3A7C0000
    assert encode_frame(decoded) == frame(vector)


# -------------------------------------------------------------- the codec API


def test_frame_codec_implements_the_guide_contract() -> None:
    codec: Codec = FrameCodec()
    data = frame(by_id("V-RESUME-001"))
    assert codec.encode(codec.decode(data, CTX)) == data


def test_profile_ref_is_one_type_across_packages() -> None:
    assert LinkApiProfileRef is ProfileRef is TransportProfileRef


def test_body_must_match_the_header_type() -> None:
    with pytest.raises(ValueError, match="SessionReject"):
        encode_frame(Frame(header(FrameType.SESSION_REJECT), RESUME))
    with pytest.raises(ValueError):
        encode_body(FrameType.BEACON, None)
    with pytest.raises(ValueError, match="unknown frame type"):
        encode_body(0x00, BEACON)
    with pytest.raises(DecodeError) as exc:
        decode_body(0xF0, memoryview(b""))
    assert exc.value.rule == "5.4/4"


@pytest.mark.parametrize("body", list(BODIES.values()), ids=lambda b: type(b).__name__)
def test_bodies_roundtrip(body: Any) -> None:
    assert roundtrip(body) == body


# -------------------------------------------------- exact lengths (step 8)


@pytest.mark.parametrize("body", [REJECT, RESUME, RESUME_ACK], ids=lambda b: type(b).__name__)
def test_fixed_size_bodies_reject_every_wrong_length(body: Any) -> None:
    ftype = next(t for t, b in BODIES.items() if b is body)
    payload = payload_of(body)
    for n in range(len(payload)):
        assert rule_of(payload[:n], ftype) == "5.4/8", n
    assert rule_of(payload + b"\x00", ftype) == "5.4/8"


@pytest.mark.parametrize("body", [REQUEST, ACCEPT], ids=lambda b: type(b).__name__)
def test_setup_frames_reject_truncation_inside_fixed_fields_and_blocks(body: Any) -> None:
    ftype = next(t for t, b in BODIES.items() if b is body)
    payload = payload_of(body)
    # Every cut ends inside a fixed field, a count, an offer or a parameter
    # block, so nothing shorter is a valid frame (the session TLVs are empty).
    for n in range(len(payload)):
        assert rule_of(payload[:n], ftype) in ("5.4/8", "5.7"), n


def test_trailing_byte_after_setup_frames_is_a_broken_tlv() -> None:
    # The session TLVs fill the rest of the payload, so one extra byte is a TLV
    # with no length byte (spec 5.7).
    assert rule_of(payload_of(REQUEST) + b"\x01", FrameType.SESSION_REQUEST) == "5.7"
    assert rule_of(payload_of(ACCEPT) + b"\x01", FrameType.SESSION_ACCEPT) == "5.7"
    assert rule_of(payload_of(BEACON) + b"\x01", FrameType.BEACON) == "5.7"


def test_beacon_shorter_than_its_fixed_fields() -> None:
    payload = payload_of(BEACON)
    for n in range(7):
        assert rule_of(payload[:n], FrameType.BEACON) == "5.4/8", n


def test_parameter_block_length_past_the_payload() -> None:
    payload = bytearray(payload_of(REQUEST))
    payload[-5] = 0x05  # parameter length 4 -> 5, one byte past the end
    assert rule_of(bytes(payload), FrameType.SESSION_REQUEST) == "5.4/8"


# ------------------------------------------------------------------- BEACON


def test_beacon_keeps_unknown_status_and_capability_bits() -> None:
    # spec 6.1: unknown status values display as unavailable; reserved capability
    # bits are never in effect (5.6), so the codec keeps both (decision 0009).
    body = dataclasses.replace(BEACON, status=0xFF, capabilities=Capability(0xFFFF))
    assert roundtrip(body) == body


def test_beacon_ttl_zero_and_missing_link_profiles() -> None:
    ttl0 = payload_of(BEACON)[:3] + b"\x00\x00" + payload_of(BEACON)[5:]
    assert rule_of(ttl0, FrameType.BEACON) == "6.1"
    with pytest.raises(ValueError, match="TTL"):
        frame_of(dataclasses.replace(BEACON, presence_ttl=0))
    no_link = dataclasses.replace(BEACON, tlvs=(MaidenheadLocator("KM18"),))
    with pytest.raises(ValueError, match="Link profiles"):
        frame_of(no_link)
    payload = payload_of(BEACON)[:7] + encode_tlv(0x01, b"KM18")
    assert rule_of(payload, FrameType.BEACON) == "6.1"


def test_beacon_tlvs_keep_wire_order_duplicates_and_critical_marks() -> None:
    tlvs = (
        MaidenheadLocator("KM18LA", critical=True),
        LinkProfiles((SIM, ProfileRef(0x0002, 3))),
        ApplicationProfiles((IM,), critical=True),
        Tlv(0x45, b""),
        LinkProfiles(()),  # spec 5.7 does not forbid an empty or repeated TLV (decision 0009)
        MaidenheadLocator("JN58TD72"),
    )
    body = dataclasses.replace(BEACON, tlvs=tlvs)
    assert roundtrip(body) == body


def test_beacon_link_profiles_must_name_a_profile() -> None:
    # spec rev 8, 6.1: the Link profiles TLVs together list at least one profile.
    empty = dataclasses.replace(BEACON, tlvs=(LinkProfiles(()), LinkProfiles((), critical=True)))
    with pytest.raises(ValueError, match="listing a profile"):
        frame_of(empty)
    payload = payload_of(BEACON)[:7] + encode_tlv(0x02, b"") + encode_tlv(0x82, b"")
    assert rule_of(payload, FrameType.BEACON) == "6.1"
    split = dataclasses.replace(
        BEACON, tlvs=(LinkProfiles(()), MaidenheadLocator("KM18"), LinkProfiles((SIM,)))
    )
    assert roundtrip(split) == split


def test_beacon_profile_list_must_be_whole_entries() -> None:
    for n in (1, 2, 4, 5):
        payload = payload_of(BEACON)[:7] + encode_tlv(0x02, bytes(n))
        assert rule_of(payload, FrameType.BEACON) == "5.7", n
    payload = payload_of(BEACON) + encode_tlv(0x83, b"\x00\x01")
    assert rule_of(payload, FrameType.BEACON) == "5.7"


def test_beacon_locator_must_be_ascii() -> None:
    payload = payload_of(BEACON) + encode_tlv(0x01, "ΚΜ".encode())
    assert rule_of(payload, FrameType.BEACON) == "5.7"


def test_beacon_encoder_refuses_what_the_decoder_would_not_return() -> None:
    for bad in (
        Tlv(0x01, b"KM18"),  # a known type must use its typed class
        Tlv(0x82, b"\x80\x01\x01"),
        Tlv(0xC5, b""),  # unknown critical
    ):
        with pytest.raises(ValueError):
            frame_of(dataclasses.replace(BEACON, tlvs=(LinkProfiles((SIM,)), bad)))
    with pytest.raises(ValueError, match="locator"):
        frame_of(
            dataclasses.replace(BEACON, tlvs=(LinkProfiles((SIM,)), MaidenheadLocator("kM18")))
        )
    with pytest.raises(ValueError, match="16 bits"):
        frame_of(dataclasses.replace(BEACON, tlvs=(LinkProfiles((ProfileRef(0x10000, 1),)),)))
    with pytest.raises(ValueError, match="8 bits"):
        frame_of(dataclasses.replace(BEACON, tlvs=(LinkProfiles((ProfileRef(1, 256),)),)))
    with pytest.raises(ValueError, match="exceeds"):
        frame_of(dataclasses.replace(BEACON, tlvs=(LinkProfiles((SIM,) * 86),)))
    for field, value in (("status", 256), ("presence_ttl", 0x10000), ("channel_profile", -1)):
        with pytest.raises(ValueError):
            frame_of(dataclasses.replace(BEACON, **{field: value}))


# ---------------------------------------------------------- SESSION_REQUEST


def test_request_counts_and_nonzero_fields() -> None:
    for kw in ({"request_id": 0}, {"initiator_half": 0}, {"link_offers": ()}):
        with pytest.raises(ValueError):
            frame_of(dataclasses.replace(REQUEST, **kw))
    with pytest.raises(ValueError, match="link offers"):
        frame_of(dataclasses.replace(REQUEST, link_offers=(SIM,) * 9))
    with pytest.raises(ValueError, match="channels"):
        frame_of(dataclasses.replace(REQUEST, channels=REQUEST.channels * 9))
    eight = dataclasses.replace(REQUEST, link_offers=(SIM,) * 8, channels=REQUEST.channels * 8)
    assert roundtrip(eight) == eight

    payload = payload_of(REQUEST)
    zero_half = payload[:2] + b"\x00\x00" + payload[4:]
    assert rule_of(zero_half, FrameType.SESSION_REQUEST) == "6.3"
    no_offer = payload[:12] + b"\x00" + payload[16:]
    assert rule_of(no_offer, FrameType.SESSION_REQUEST) == "6.3"
    nine_offers = payload[:12] + b"\x09" + b"\x80\x01\x01" * 9 + payload[16:]
    assert rule_of(nine_offers, FrameType.SESSION_REQUEST) == "6.3"
    nine_channels = payload[:16] + b"\x09" + payload[17:] * 9
    assert rule_of(nine_channels, FrameType.SESSION_REQUEST) == "6.3"


def test_request_with_no_channels_and_several_offers() -> None:
    body = dataclasses.replace(REQUEST, link_offers=(SIM, ProfileRef(0x0003, 2)), channels=())
    assert roundtrip(body) == body


def test_request_parameter_blocks() -> None:
    # spec 5.7: 0x10-0x3F belong to the application profile and pass through,
    # critical or not; any other base type is unknown in a parameter block.
    params = (Tlv(0x90, b"\x01"), Tlv(0x3F, b""), Tlv(0x45, b"\xaa"), Tlv(0x01, b"KM18"))
    body = dataclasses.replace(REQUEST, channels=(ChannelRequest(IM, params),))
    assert roundtrip(body) == body
    for critical_unknown in (0x81, 0xC5, 0x8F, 0xC0):
        with pytest.raises(ValueError, match="critical"):
            frame_of(
                dataclasses.replace(
                    REQUEST, channels=(ChannelRequest(IM, (Tlv(critical_unknown, b""),)),)
                )
            )
        payload = payload_of(REQUEST)[:17] + b"\x00\x01\x01\x02" + bytes([critical_unknown, 0])
        assert rule_of(payload, FrameType.SESSION_REQUEST) == "5.7", critical_unknown
    big = (Tlv(0x10, bytes(200)), Tlv(0x11, bytes(60)))
    with pytest.raises(ValueError, match="parameter block"):
        frame_of(dataclasses.replace(REQUEST, channels=(ChannelRequest(IM, big),)))


def test_request_session_tlvs_are_all_unknown_in_v1() -> None:
    # spec 6.3: none defined. Even 0x01-0x03 are unknown outside BEACON (decision 0009).
    body = dataclasses.replace(REQUEST, tlvs=(Tlv(0x01, b"KM18"), Tlv(0x7F, b"\x00")))
    assert roundtrip(body) == body
    for critical in (0x81, 0x82, 0x90, 0xFF):
        payload = payload_of(REQUEST) + encode_tlv(critical, b"")
        assert rule_of(payload, FrameType.SESSION_REQUEST) == "5.7", critical
        with pytest.raises(ValueError, match="critical"):
            frame_of(dataclasses.replace(REQUEST, tlvs=(Tlv(critical, b""),)))


def test_request_field_ranges() -> None:
    for field, value in (
        ("request_id", 0x10000),
        ("initiator_half", -1),
        ("capabilities", 0x10000),
        ("max_record", 1 << 32),
        ("credit", 0x10000),
    ):
        with pytest.raises(ValueError):
            frame_of(dataclasses.replace(REQUEST, **{field: value}))
    with pytest.raises(ValueError):
        frame_of(dataclasses.replace(REQUEST, channels=(ChannelRequest(ProfileRef(-1, 1), ()),)))


# ----------------------------------------------------------- SESSION_ACCEPT


def test_accept_leaves_the_initiator_checks_to_the_initiator() -> None:
    # spec 6.4: echo, offered profile, capability subset and channel count are
    # verified by the initiator, so the codec decodes any of them (decision 0009).
    odd = dataclasses.replace(
        ACCEPT,
        request_id=0,
        session_id=0,
        capabilities=Capability(0xFFFF),
        link=ProfileRef(0xFFFF, 0),
        channels=(ChannelResult(0, ()),) * 12,
    )
    assert roundtrip(odd) == odd


def test_profile_0_is_never_sent_but_still_decoded() -> None:
    # Spec 5.8 reserves 0x0000 as invalid (decision 0081). A station cannot encode
    # it; a received one still decodes, so the session layer can refuse it.
    with pytest.raises(ValueError, match="0x0000"):
        frame_of(dataclasses.replace(ACCEPT, link=ProfileRef(0, 1)))
    payload = bytearray(payload_of(ACCEPT))
    at = payload.find(bytes.fromhex("8001"))  # the accepted link profile, Pyrsos-SIM
    payload[at : at + 2] = b"\x00\x00"
    data = encode_envelope(header(FrameType.SESSION_ACCEPT), bytes(payload))
    assert decode_frame(data, CTX).body.link.profile_id == 0  # type: ignore[union-attr]


def test_accept_channel_results() -> None:
    mixed = dataclasses.replace(
        ACCEPT,
        channels=(ChannelResult(0, ()), ChannelResult(4, ()), ChannelResult(0xEE, ())),
    )
    assert roundtrip(mixed) == mixed
    with pytest.raises(ValueError, match="empty unless status 0"):
        frame_of(dataclasses.replace(ACCEPT, channels=(ChannelResult(1, (IM_MAX_TEXT,)),)))
    payload = bytearray(payload_of(ACCEPT))
    payload[18] = 0x01  # channel status 0 -> 1, parameters still present
    assert rule_of(bytes(payload), FrameType.SESSION_ACCEPT) == "6.4"
    with pytest.raises(ValueError, match="count byte"):
        frame_of(dataclasses.replace(ACCEPT, channels=(ChannelResult(0, ()),) * 256))
    with pytest.raises(ValueError):
        frame_of(dataclasses.replace(ACCEPT, channels=(ChannelResult(256, ()),)))
    with pytest.raises(ValueError):
        frame_of(dataclasses.replace(ACCEPT, session_id=1 << 32))


def test_accept_session_tlvs() -> None:
    body = dataclasses.replace(ACCEPT, tlvs=(Tlv(0x40, b"\x01\x02"),))
    assert roundtrip(body) == body
    assert rule_of(payload_of(ACCEPT) + b"\xc0\x00", FrameType.SESSION_ACCEPT) == "5.7"


# ---------------------------------------------------- SESSION_REJECT, RESUME


def test_reject_keeps_unknown_reasons() -> None:
    # spec 6.5: every reason ends the attempt; an unknown one reads as unspecified.
    body = SessionReject(0xFFFF, 0xFF, 0)
    assert roundtrip(body) == body
    with pytest.raises(ValueError):
        frame_of(SessionReject(1, 256, 0))


def test_resume_cause_and_transition_id() -> None:
    qsy = Resume(0x3A7C51E2, ResumeCause.QSY_FAILURE, 7)
    assert roundtrip(qsy) == qsy
    for cause, tid in ((0, 1), (1, 0), (2, 0), (0xFF, 5)):
        payload = bytes.fromhex("3A7C51E2") + bytes([cause]) + tid.to_bytes(2, "big")
        assert rule_of(payload, FrameType.RESUME) == "8.3", (cause, tid)
    for bad in (Resume(1, ResumeCause.LINK_LOSS, 1), Resume(1, ResumeCause.QSY_FAILURE, 0)):
        with pytest.raises(ValueError, match="transition ID"):
            frame_of(bad)
    with pytest.raises(ValueError):
        frame_of(Resume(-1, ResumeCause.LINK_LOSS, 0))


def test_resume_ack_status() -> None:
    for status in ResumeStatus:
        body = ResumeAck(0x3A7C51E2, status, 0xFFFF)
        assert roundtrip(body) == body
    for status in (3, 0x80, 0xFF):
        payload = bytes.fromhex("3A7C51E2") + bytes([status]) + b"\x00\x00"
        assert rule_of(payload, FrameType.RESUME_ACK) == "8.3", status
    with pytest.raises(ValueError):
        frame_of(ResumeAck(1, 3, 0))
    with pytest.raises(ValueError):
        frame_of(ResumeAck(1, ResumeStatus.RESUMED, 0x10000))


# -------------------------------------------------------------- TLV helpers


@pytest.mark.parametrize(
    "text",
    ["KM18", "AA00", "RR99", "KM18LA", "AA00AA", "RR99XX", "JN58TD72", "KM18LA00XX", "AR09AX09XA"],
)
def test_valid_locators(text: str) -> None:
    assert valid_locator(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "K",
        "KM1",
        "KM18L",
        "KM18LA0",
        "KM18LA00X",
        "KM18LA00XXA",
        "KM18LA00XX00",
        "SM18",  # field above R
        "KS18",
        "km18",  # lowercase
        "QKM1A",  # square must be digits
        "KMA8",
        "KM18YA",  # subsquare above X
        "KM18AY",
        "KM181A",
        "KM18LAA0",  # extended square must be digits
        "KM18LA0A",
        "KM18LA00YA",  # extended subsquare above X
        "KM18LA0000",
        "KM18la",
        "@M18",
        "K[18",
    ],
)
def test_invalid_locators(text: str) -> None:
    assert not valid_locator(text)


def test_split_tlvs_structure() -> None:
    view = memoryview(b"\x01\x00\x02\x02ab\x45\x01z")
    parts = [(t, bytes(v)) for t, v in split_tlvs(view)]
    assert parts == [(0x01, b""), (0x02, b"ab"), (0x45, b"z")]
    assert split_tlvs(memoryview(b"")) == []
    for bad in (b"\x01", b"\x01\x01", b"\x01\x00\x02", b"\x01\x02a"):
        with pytest.raises(DecodeError) as exc:
            split_tlvs(memoryview(bad))
        assert exc.value.rule == "5.7", bad


def test_encode_tlv_limits() -> None:
    assert encode_tlv(0x45, bytes(255))[:2] == b"\x45\xff"
    with pytest.raises(ValueError):
        encode_tlv(0x45, bytes(256))
    with pytest.raises(ValueError):
        encode_tlv(0x100, b"")


def test_tlv_critical_and_base() -> None:
    assert (Tlv(0xC5, b"").critical, Tlv(0xC5, b"").base) == (True, 0x45)
    assert (Tlv(0x45, b"").critical, Tlv(0x45, b"").base) == (False, 0x45)
    assert is_app_parameter(0x10) and is_app_parameter(0x3F)
    assert not is_app_parameter(0x0F) and not is_app_parameter(0x40)
    kept = decode_plain_tlvs(memoryview(b"\x90\x00"), is_app_parameter)
    assert kept == (Tlv(0x90, b""),)
