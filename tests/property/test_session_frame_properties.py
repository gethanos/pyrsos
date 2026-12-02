# SPDX-License-Identifier: AGPL-3.0-or-later
"""Session frame bodies: round trip and robustness (T1.5; full fuzzing in T1.8)."""

import dataclasses

import pytest
from hypothesis import given
from hypothesis import strategies as st

from pyrsos.codec import (
    AckAccepted,
    AckPartial,
    AckReceived,
    AckRejected,
    CallsignId,
    ChannelClose,
    ChannelOpen,
    ChannelOpenReply,
    Datagram,
    DecodeAction,
    DecodeContext,
    DecodeError,
    Disconnect,
    DisconnectAck,
    Error,
    Frame,
    LinkProbe,
    LinkProbeReply,
    ProfileRef,
    QsyAccept,
    QsyCandidate,
    QsyCommit,
    QsyCommitAck,
    QsyPropose,
    QsyReject,
    RecordAck,
    RecordCancel,
    RecordFragment,
    RecordSingle,
    SessionHeader,
    Tlv,
    decode_frame,
    encode_body,
    encode_envelope,
    encode_frame,
)
from pyrsos.codec.registry import ErrorCode, FrameType
from pyrsos.codec.tlv import is_app_parameter

BIG = DecodeContext(mtu=65536, discovery_max=65536)

u8, u16, u32 = st.integers(0, 0xFF), st.integers(0, 0xFFFF), st.integers(0, 0xFFFFFFFF)
nonzero16 = st.integers(1, 0xFFFF)
data_channel = st.integers(1, 254)
data = st.binary(min_size=1, max_size=40)
callsign = st.sampled_from(["SV1TEU", "QD1ABC", "SV1TEU/P", "DL/SV1TEU", "QK1A"])
refs = st.builds(ProfileRef, nonzero16, u8)  # 0x0000 is never sent (spec 5.8; 0081)
value = st.binary(max_size=8)
params = st.lists(
    st.one_of(
        st.builds(Tlv, st.integers(0, 0xFF).filter(lambda t: is_app_parameter(t & 0x7F)), value),
        st.builds(Tlv, st.integers(0, 0x7F).filter(lambda t: not is_app_parameter(t)), value),
    ),
    max_size=3,
).map(tuple)


@st.composite
def fragments(draw: st.DrawFn) -> RecordFragment:
    count = draw(st.integers(2, 0xFFFF))
    index = draw(st.integers(0, count - 1))
    return RecordFragment(draw(data_channel), draw(u16), index, count, draw(data))


ack_entries = st.one_of(
    st.builds(AckPartial, u8, u16, u16, st.binary(min_size=1, max_size=32)),
    st.builds(AckReceived, u8, u16),
    st.builds(AckAccepted, u8, u16),
    st.builds(AckRejected, u8, u16, u8),
)

bodies = st.one_of(
    st.builds(LinkProbe, u16, u16, u32),
    st.builds(LinkProbeReply, u16, u16, u32, st.none() | st.integers(-127, 127), u16),
    st.builds(CallsignId, callsign),
    st.builds(Disconnect, u8, callsign),
    st.builds(DisconnectAck, u8),
    st.builds(Error, u16, u8, u16),
    st.builds(ChannelOpen, u8, refs, params),
    st.one_of(
        st.builds(ChannelOpenReply, u8, st.just(0), params),
        st.builds(ChannelOpenReply, u8, st.integers(1, 0xFF), st.just(())),
    ),
    st.builds(ChannelClose, u8, u8),
    st.builds(RecordSingle, data_channel, u16, data),
    fragments(),
    st.builds(RecordAck, u16, st.lists(ack_entries, min_size=1, max_size=16).map(tuple)),
    st.builds(RecordCancel, data_channel, u16),
    st.builds(Datagram, data_channel, data),
    st.builds(
        QsyPropose,
        nonzero16,
        u16,
        st.lists(st.builds(QsyCandidate, u32, u16), min_size=1, max_size=3).map(tuple),
    ),
    st.builds(QsyAccept, nonzero16, u8),
    st.builds(QsyReject, nonzero16, u8),
    st.builds(QsyCommit, nonzero16, u8, u16, u16, u8),
    st.builds(QsyCommitAck, nonzero16, u8),
)

TYPES = {
    LinkProbe: FrameType.LINK_PROBE,
    LinkProbeReply: FrameType.LINK_PROBE_REPLY,
    CallsignId: FrameType.CALLSIGN_ID,
    Disconnect: FrameType.DISCONNECT,
    DisconnectAck: FrameType.DISCONNECT_ACK,
    Error: FrameType.ERROR,
    ChannelOpen: FrameType.CHANNEL_OPEN,
    ChannelOpenReply: FrameType.CHANNEL_OPEN_REPLY,
    ChannelClose: FrameType.CHANNEL_CLOSE,
    RecordSingle: FrameType.RECORD_SINGLE,
    RecordFragment: FrameType.RECORD_FRAGMENT,
    RecordAck: FrameType.RECORD_ACK,
    RecordCancel: FrameType.RECORD_CANCEL,
    Datagram: FrameType.DATAGRAM,
    QsyPropose: FrameType.QSY_PROPOSE,
    QsyAccept: FrameType.QSY_ACCEPT,
    QsyReject: FrameType.QSY_REJECT,
    QsyCommit: FrameType.QSY_COMMIT,
    QsyCommitAck: FrameType.QSY_COMMIT_ACK,
}


@given(bodies, u32, u16, st.booleans(), st.booleans())
def test_decode_inverts_encode(
    body: object, session_id: int, seq: int, dir_responder: bool, poll: bool
) -> None:
    header = SessionHeader(TYPES[type(body)], session_id, seq, dir_responder, poll)
    frame = Frame(header, body)
    encoded = encode_frame(frame)
    assert decode_frame(encoded, BIG) == frame
    assert encode_frame(decode_frame(encoded, BIG)) == encoded


@st.composite
def damaged_payloads(draw: st.DrawFn) -> tuple[FrameType, bytes]:
    """A valid body's payload with one byte changed, inserted or the tail cut."""
    body = draw(bodies)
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
        st.tuples(st.sampled_from(sorted(TYPES.values())), st.binary(max_size=80)),
        damaged_payloads(),
    )
)
def test_arbitrary_payloads_decode_reject_or_ask_for_error_only_on_channels(
    case: tuple[FrameType, bytes],
) -> None:
    ftype, payload = case
    encoded = encode_envelope(SessionHeader(ftype, 0x3A7C51E2, 1, False, False), payload)
    try:
        frame = decode_frame(encoded, BIG)
    except DecodeError as e:
        if e.action is DecodeAction.ERROR:
            # spec 8.6: ERROR only for record data or a cancel on a reserved channel.
            assert ftype in (
                FrameType.RECORD_SINGLE,
                FrameType.RECORD_FRAGMENT,
                FrameType.RECORD_CANCEL,
            )
            assert (e.rule, e.error_code) == ("7.1", ErrorCode.INVALID_CHANNEL)
            assert payload[0] in (0, 255)
        else:
            assert e.error_code is None
        return
    if _carries_profile_0(frame):
        # Received, it decodes, so the session layer can refuse it; a station never
        # sends it (spec 5.8, decision 0081).
        with pytest.raises(ValueError, match="0x0000"):
            encode_frame(frame)
        return
    assert encode_frame(frame) == encoded


def _carries_profile_0(item: object) -> bool:
    if isinstance(item, ProfileRef):
        return item.profile_id == 0
    if isinstance(item, tuple | list):
        return any(_carries_profile_0(x) for x in item)
    if dataclasses.is_dataclass(item) and not isinstance(item, type):
        return any(_carries_profile_0(getattr(item, f.name)) for f in dataclasses.fields(item))
    return False
