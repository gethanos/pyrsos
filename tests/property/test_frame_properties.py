# SPDX-License-Identifier: AGPL-3.0-or-later
"""Discovery frame bodies: round trip and robustness (T1.4; full fuzzing in T1.8)."""

import dataclasses

import pytest
from hypothesis import given
from hypothesis import strategies as st

from pyrsos.codec import (
    ApplicationProfiles,
    Beacon,
    ChannelRequest,
    ChannelResult,
    DecodeContext,
    DecodeError,
    DiscoveryHeader,
    Frame,
    LinkProfiles,
    MaidenheadLocator,
    ProfileRef,
    Resume,
    ResumeAck,
    SessionAccept,
    SessionReject,
    SessionRequest,
    Tlv,
    decode_frame,
    encode_body,
    encode_envelope,
    encode_frame,
)
from pyrsos.codec.registry import Capability, FrameType, ResumeCause, ResumeStatus
from pyrsos.codec.tlv import is_app_parameter

# Generated frames can exceed the Pyrsos-SIM discovery maximum; these tests are
# about the bodies, so they decode without a profile size limit.
BIG = DecodeContext(mtu=65536, discovery_max=65536)

u8, u16, u32 = st.integers(0, 0xFF), st.integers(0, 0xFFFF), st.integers(0, 0xFFFFFFFF)
nonzero16 = st.integers(1, 0xFFFF)
caps = u16.map(Capability)
callsign = st.sampled_from(["SV1TEU", "QD1ABC", "SV1TEU/P", "DL/SV1TEU", "QK1A", "VK2/QG4XY/MM"])
refs = st.builds(ProfileRef, nonzero16, u8)  # 0x0000 is never sent (spec 5.8; 0081)
value = st.binary(max_size=12)

letters_r, letters_x = "ABCDEFGHIJKLMNOPQR", "ABCDEFGHIJKLMNOPQRSTUVWX"
digits = "0123456789"


@st.composite
def locators(draw: st.DrawFn) -> str:
    alphabets = [letters_r, digits, letters_x, digits, letters_x]
    pairs = draw(st.integers(2, 5))
    return "".join(draw(st.text(alphabets[k], min_size=2, max_size=2)) for k in range(pairs))


unknown_beacon_tlv = st.builds(
    Tlv, st.integers(0, 0x7F).filter(lambda b: b not in (1, 2, 3)), value
)
beacon_tlv = st.one_of(
    st.builds(MaidenheadLocator, locators(), st.booleans()),
    st.builds(LinkProfiles, st.lists(refs, max_size=4).map(tuple), st.booleans()),
    st.builds(ApplicationProfiles, st.lists(refs, max_size=4).map(tuple), st.booleans()),
    unknown_beacon_tlv,
)


@st.composite
def beacon_tlvs(draw: st.DrawFn) -> tuple[object, ...]:
    tlvs = draw(st.lists(beacon_tlv, max_size=4))
    link = LinkProfiles(tuple(draw(st.lists(refs, min_size=1, max_size=3))))
    tlvs.insert(draw(st.integers(0, len(tlvs))), link)
    return tuple(tlvs)


param_tlv = st.one_of(
    st.builds(Tlv, st.integers(0, 0xFF).filter(lambda t: is_app_parameter(t & 0x7F)), value),
    st.builds(Tlv, st.integers(0, 0x7F).filter(lambda t: not is_app_parameter(t)), value),
)
params = st.lists(param_tlv, max_size=3).map(tuple)
session_tlvs = st.lists(st.builds(Tlv, st.integers(0, 0x7F), value), max_size=3).map(tuple)

beacons = st.builds(Beacon, u8, caps, nonzero16, u16, beacon_tlvs())
requests = st.builds(
    SessionRequest,
    nonzero16,
    nonzero16,
    caps,
    u32,
    u16,
    st.lists(refs, min_size=1, max_size=8).map(tuple),
    st.lists(st.builds(ChannelRequest, refs, params), max_size=8).map(tuple),
    session_tlvs,
)
channel_results = st.one_of(
    st.builds(ChannelResult, st.just(0), params),
    st.builds(ChannelResult, st.integers(1, 0xFF), st.just(())),
)
accepts = st.builds(
    SessionAccept,
    u16,
    u32,
    caps,
    u32,
    u16,
    refs,
    st.lists(channel_results, max_size=10).map(tuple),
    session_tlvs,
)
rejects = st.builds(SessionReject, u16, u8, u16)
resumes = st.one_of(
    st.builds(Resume, u32, st.just(ResumeCause.LINK_LOSS), st.just(0)),
    st.builds(Resume, u32, st.just(ResumeCause.QSY_FAILURE), nonzero16),
)
resume_acks = st.builds(ResumeAck, u32, st.sampled_from(ResumeStatus), u16)

TYPES = {
    Beacon: FrameType.BEACON,
    SessionRequest: FrameType.SESSION_REQUEST,
    SessionAccept: FrameType.SESSION_ACCEPT,
    SessionReject: FrameType.SESSION_REJECT,
    Resume: FrameType.RESUME,
    ResumeAck: FrameType.RESUME_ACK,
}


@given(
    st.one_of(beacons, requests, accepts, rejects, resumes, resume_acks), u16, callsign, callsign
)
def test_decode_inverts_encode(body: object, seq: int, src: str, dst: str) -> None:
    ftype = TYPES[type(body)]
    frame = Frame(DiscoveryHeader(ftype, seq, src, dst), body)
    data = encode_frame(frame)
    assert decode_frame(data, BIG) == frame
    assert encode_frame(decode_frame(data, BIG)) == data


@st.composite
def damaged_payloads(draw: st.DrawFn) -> tuple[FrameType, bytes]:
    """A valid body's payload with one byte changed, inserted or the tail cut."""
    body = draw(st.one_of(beacons, requests, accepts, rejects, resumes, resume_acks))
    ftype = TYPES[type(body)]
    payload = bytearray(encode_body(ftype, body))
    where = draw(st.integers(0, len(payload)))
    how = draw(st.sampled_from(["set", "insert", "cut"]))
    if how == "cut":
        del payload[where:]
    elif how == "insert":
        payload.insert(where, draw(u8))
    elif where < len(payload):
        payload[where] = draw(u8)
    return ftype, bytes(payload)


@given(
    st.one_of(
        st.tuples(st.sampled_from(sorted(TYPES.values())), st.binary(max_size=120)),
        damaged_payloads(),
    )
)
def test_arbitrary_payloads_never_raise_anything_but_decode_error(
    case: tuple[FrameType, bytes],
) -> None:
    ftype, payload = case
    dst = None if ftype is FrameType.BEACON else "QD1ABC"
    data = encode_envelope(DiscoveryHeader(ftype, 1, "SV1TEU", dst), payload)
    try:
        frame = decode_frame(data, BIG)
    except DecodeError:
        return
    if _carries_profile_0(frame):
        # Received, it decodes, so the session layer can refuse it; a station never
        # sends it (spec 5.8, decision 0081).
        with pytest.raises(ValueError, match="0x0000"):
            encode_frame(frame)
        return
    assert encode_frame(frame) == data


def _carries_profile_0(item: object) -> bool:
    if isinstance(item, ProfileRef):
        return item.profile_id == 0
    if isinstance(item, tuple | list):
        return any(_carries_profile_0(x) for x in item)
    if dataclasses.is_dataclass(item) and not isinstance(item, type):
        return any(_carries_profile_0(getattr(item, f.name)) for f in dataclasses.fields(item))
    return False
