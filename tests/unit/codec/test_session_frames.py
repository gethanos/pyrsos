# SPDX-License-Identifier: AGPL-3.0-or-later
"""Session-envelope frame bodies: spec 5.4 step 8, 7.1-7.8, 8.1, 8.4-8.6, 12.2 (T1.5)."""

import dataclasses
from typing import Any

import pytest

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
    decode_body,
    decode_envelope,
    decode_frame,
    encode_body,
    encode_envelope,
    encode_frame,
)
from pyrsos.codec.registry import Envelope, ErrorCode, FrameType
from tests.golden import by_id, ctx_sim, frame, session_expectation, vectors

CTX = ctx_sim()
IM = ProfileRef(0x0001, 1)
SID = 0x3A7C51E2

SESSION_VECTORS = [v for v in vectors()["frames_valid"] if v["envelope"] == "session"]

# Invalid session vectors and the (rule, action, ERROR code) each one gets.
SESSION_REJECTS = {
    "X-TRUNC-001": ("5.4/8", DecodeAction.DISCARD, None),
    "X-FRAG-COUNT-001": ("7.2", DecodeAction.DISCARD, None),
    "X-FRAG-INDEX-001": ("7.2", DecodeAction.DISCARD, None),
    "X-FRAG-EMPTY-001": ("7.2", DecodeAction.DISCARD, None),
    "X-RECORD-EMPTY-001": ("7.2", DecodeAction.DISCARD, None),
    "X-CHANNEL-0-001": ("7.1", DecodeAction.ERROR, ErrorCode.INVALID_CHANNEL),
    "X-ACK-COUNT-001": ("7.4", DecodeAction.DISCARD, None),
    "X-ACK-BITMAP-001": ("7.4", DecodeAction.DISCARD, None),
    "X-ACK-STATUS-001": ("7.4", DecodeAction.DISCARD, None),
    "X-DISCONNECT-CALLSIGN-001": ("4.1", DecodeAction.DISCARD, None),
    "X-QSY-COUNT-001": ("12.2", DecodeAction.DISCARD, None),
    "X-QSY-TID-001": ("12.2", DecodeAction.DISCARD, None),
}

BODIES: dict[FrameType, Any] = {
    FrameType.LINK_PROBE: LinkProbe(5, 0, 0),
    FrameType.LINK_PROBE_REPLY: LinkProbeReply(5, 0, 1794916800, -7, 48),
    FrameType.CALLSIGN_ID: CallsignId("SV1TEU/P"),
    FrameType.DISCONNECT: Disconnect(0, "SV1TEU"),
    FrameType.DISCONNECT_ACK: DisconnectAck(0),
    FrameType.ERROR: Error(5, 0x31, 17),
    FrameType.CHANNEL_OPEN: ChannelOpen(2, IM, (Tlv(0x10, b"\x10\x00"),)),
    FrameType.CHANNEL_OPEN_REPLY: ChannelOpenReply(2, 0, (Tlv(0x10, b"\x04\x00"),)),
    FrameType.CHANNEL_CLOSE: ChannelClose(2, 0),
    FrameType.RECORD_SINGLE: RecordSingle(1, 0, b"\x01\x01record"),
    FrameType.RECORD_FRAGMENT: RecordFragment(1, 1, 2, 11, b"fragment"),
    FrameType.RECORD_ACK: RecordAck(64, (AckAccepted(1, 0),)),
    FrameType.RECORD_CANCEL: RecordCancel(1, 3),
    FrameType.DATAGRAM: Datagram(128, b"T=21.5C"),
    FrameType.QSY_PROPOSE: QsyPropose(1, 30, (QsyCandidate(14105000, 3),)),
    FrameType.QSY_ACCEPT: QsyAccept(1, 1),
    FrameType.QSY_REJECT: QsyReject(1, 2),
    FrameType.QSY_COMMIT: QsyCommit(1, 1, 450, 600, 2),
    FrameType.QSY_COMMIT_ACK: QsyCommitAck(1, 1),
}
FIXED_SIZE = [
    FrameType.LINK_PROBE,
    FrameType.LINK_PROBE_REPLY,
    FrameType.DISCONNECT_ACK,
    FrameType.ERROR,
    FrameType.CHANNEL_CLOSE,
    FrameType.RECORD_CANCEL,
    FrameType.QSY_ACCEPT,
    FrameType.QSY_REJECT,
    FrameType.QSY_COMMIT,
    FrameType.QSY_COMMIT_ACK,
]


def ftype_of(body: Any) -> FrameType:
    return next(t for t, b in BODIES.items() if type(b) is type(body))


def hdr(ftype: FrameType) -> SessionHeader:
    return SessionHeader(ftype, SID, 1, False, True)


def roundtrip(body: Any) -> Any:
    data = encode_frame(Frame(hdr(ftype_of(body)), body))
    decoded = decode_frame(data, CTX)
    assert encode_frame(decoded) == data
    return decoded.body


def rejected(ftype: FrameType, payload: bytes) -> DecodeError:
    with pytest.raises(DecodeError) as exc:
        decode_frame(encode_envelope(hdr(ftype), payload), CTX)
    return exc.value


def discarded(ftype: FrameType, payload: bytes) -> str:
    err = rejected(ftype, payload)
    assert (err.action, err.error_code) == (DecodeAction.DISCARD, None)
    return err.rule


def refused(body: Any, match: str | None = None) -> None:
    with pytest.raises(ValueError, match=match):
        encode_body(ftype_of(body), body)


# ------------------------------------------------------------------ vectors


@pytest.mark.parametrize("vector", SESSION_VECTORS, ids=lambda v: v["id"])
def test_session_vector_decodes_to_its_fields_and_reencodes(vector: dict[str, Any]) -> None:
    data = frame(vector)
    decoded = decode_frame(data, CTX)
    assert (decoded.header, decoded.body) == session_expectation(vector)
    assert encode_body(decoded.header.type, decoded.body).hex().upper() == vector["payload_hex"]
    assert encode_frame(decoded) == data


def test_every_session_frame_type_has_a_valid_vector_and_a_body() -> None:
    session_types = {t for t in FrameType if t.envelope is Envelope.SESSION}
    assert {FrameType[v["fields"]["type"]] for v in SESSION_VECTORS} == session_types
    assert set(BODIES) == session_types


@pytest.mark.parametrize(("vid", "expected"), sorted(SESSION_REJECTS.items()))
def test_invalid_session_vector_rejected_by_its_rule(
    vid: str, expected: tuple[str, DecodeAction, int | None]
) -> None:
    vector = by_id(vid)
    data = frame(vector)
    raw = decode_envelope(data, CTX)  # the envelope is valid: the body is not
    with pytest.raises(DecodeError) as exc:
        decode_body(raw.header.type, raw.payload)
    assert (exc.value.rule, exc.value.action, exc.value.error_code) == expected
    assert vector["spec_rule"].replace(" step ", "/") == expected[0]
    assert vector["expected"] == ("discard; ERROR 0x0003" if expected[2] else "discard")


@pytest.mark.parametrize("body", list(BODIES.values()), ids=lambda b: type(b).__name__)
def test_bodies_roundtrip(body: Any) -> None:
    assert roundtrip(body) == body


# ----------------------------------------------------------- exact lengths


@pytest.mark.parametrize("ftype", FIXED_SIZE, ids=lambda t: t.name)
def test_fixed_size_bodies_reject_every_wrong_length(ftype: FrameType) -> None:
    payload = encode_body(ftype, BODIES[ftype])
    for n in range(len(payload)):
        assert discarded(ftype, payload[:n]) == "5.4/8", n
    assert discarded(ftype, payload + b"\x00") == "5.4/8"


def test_record_frames_shorter_than_their_headers() -> None:
    for ftype, head in (
        (FrameType.RECORD_SINGLE, 3),
        (FrameType.RECORD_FRAGMENT, 7),
        (FrameType.CHANNEL_OPEN, 4),
        (FrameType.CHANNEL_OPEN_REPLY, 2),
        (FrameType.RECORD_ACK, 3),
        (FrameType.QSY_PROPOSE, 5),
        (FrameType.DATAGRAM, 1),
    ):
        payload = encode_body(ftype, BODIES[ftype])
        for n in range(head):
            assert discarded(ftype, payload[:n]) == "5.4/8", (ftype.name, n)


# ---------------------------------------------------------- probes and IDs


def test_probe_reply_snr() -> None:
    for snr in (-127, -1, 0, 127, None):
        body = LinkProbeReply(1, 2, 3, snr, 4)
        assert roundtrip(body) == body
    unknown = encode_body(FrameType.LINK_PROBE_REPLY, LinkProbeReply(1, 0, 0, None, 0))
    assert unknown[8] == 0x80  # spec 8.1: 0x80 = unknown
    for bad in (-128, 128):
        refused(LinkProbeReply(1, 0, 0, bad, 0), "SNR")


def test_probe_fields_are_not_restricted() -> None:
    # spec 8.1 gives no range beyond the field size; IDs are matched by the machines.
    for body in (LinkProbe(0, 0xFFFF, 0xFFFFFFFF), LinkProbeReply(0, 0xFFFF, 0, 0, 0xFFFF)):
        assert roundtrip(body) == body
    refused(LinkProbe(0x10000, 0, 0))
    refused(LinkProbe(0, 0, 1 << 32))


def test_callsign_fields() -> None:
    for body in (CallsignId("QK1A"), Disconnect(6, "VK2/QG4XY/MM"), Disconnect(0xFF, "SV1TEU")):
        assert roundtrip(body) == body
    for ftype, prefix in ((FrameType.CALLSIGN_ID, b""), (FrameType.DISCONNECT, b"\x00")):
        # Length 0 or 13 is rejected from the length byte, before reading.
        assert discarded(ftype, prefix + b"\x00") == "4.1"
        assert discarded(ftype, prefix + b"\x0d" + b"A" * 13) == "4.1"
        assert discarded(ftype, prefix + b"\x0d") == "4.1"
        for bad in (b"sv1teu", b"/SV1TEU", b"SV1TEU/", b"SV1//P", b"SV1\xceA"):
            assert discarded(ftype, prefix + bytes([len(bad)]) + bad) == "4.1", bad
        assert discarded(ftype, prefix + b"\x06SV1TE") == "5.4/8"  # truncated
        assert discarded(ftype, prefix + b"\x06SV1TEUX") == "5.4/8"  # trailing
    assert discarded(FrameType.DISCONNECT, b"") == "5.4/8"
    refused(CallsignId("sv1teu"), "canonical")
    refused(Disconnect(0, "SV1TEU/"), "canonical")
    refused(Disconnect(256, "SV1TEU"))


def test_error_and_disconnect_ack_keep_any_code() -> None:
    # spec 8.6: ERROR is diagnostic, so an unknown code is still reported.
    for body in (Error(0xFFFF, 0xFF, 0xFFFF), Error(0, 0, 0), DisconnectAck(0xFF)):
        assert roundtrip(body) == body
    refused(Error(0x10000, 0, 0))
    refused(Error(1, 0x100, 0))
    refused(DisconnectAck(-1))


# ----------------------------------------------------------------- channels


def test_channel_open_decodes_any_channel_number() -> None:
    # spec 7.1: a number in use or out of range is answered with status 5, which
    # needs the channel table, so the codec decodes 0, 255 and either range.
    for ch in (0, 1, 127, 128, 254, 255):
        body = ChannelOpen(ch, IM, ())
        assert roundtrip(body) == body


def test_channel_open_parameters() -> None:
    params = (Tlv(0x90, b"\x01"), Tlv(0x45, b""), Tlv(0x01, b"KM18"))
    body = ChannelOpen(130, ProfileRef(0x8000, 0), params)
    assert roundtrip(body) == body
    payload = encode_body(FrameType.CHANNEL_OPEN, ChannelOpen(2, IM, ()))
    assert discarded(FrameType.CHANNEL_OPEN, payload + b"\x81\x00") == "5.7"
    assert discarded(FrameType.CHANNEL_OPEN, payload + b"\x10\x05\x00") == "5.7"
    refused(ChannelOpen(2, IM, (Tlv(0xC5, b""),)), "critical")
    refused(ChannelOpen(256, IM, ()))
    refused(ChannelOpen(2, ProfileRef(1, 256), ()))


def test_channel_open_reply() -> None:
    for status in (1, 5, 0xEE):
        body = ChannelOpenReply(200, status, ())
        assert roundtrip(body) == body
    assert discarded(FrameType.CHANNEL_OPEN_REPLY, b"\x02\x01\x10\x02\x04\x00") == "7.1"
    refused(ChannelOpenReply(2, 1, (Tlv(0x10, b"\x04\x00"),)), "empty unless status 0")
    refused(ChannelOpenReply(2, 256, ()))
    assert discarded(FrameType.CHANNEL_OPEN_REPLY, b"\x02\x00\x81\x00") == "5.7"


def test_channel_close_keeps_reasons_and_numbers() -> None:
    for body in (ChannelClose(0, 3), ChannelClose(255, 0xFF)):
        assert roundtrip(body) == body
    refused(ChannelClose(2, 256))


# ------------------------------------------------------------------ records


def invalid_channel(ftype: FrameType, payload: bytes) -> None:
    err = rejected(ftype, payload)
    assert (err.rule, err.action, err.error_code) == (
        "7.1",
        DecodeAction.ERROR,
        ErrorCode.INVALID_CHANNEL,
    )


@pytest.mark.parametrize("channel", [0, 255])
def test_record_frames_on_a_reserved_channel_get_error_0x0003(channel: int) -> None:
    ch = bytes([channel])
    invalid_channel(FrameType.RECORD_SINGLE, ch + b"\x00\x07x")
    invalid_channel(FrameType.RECORD_FRAGMENT, ch + b"\x00\x07\x00\x00\x00\x02x")
    invalid_channel(FrameType.RECORD_CANCEL, ch + b"\x00\x07")
    for body in (
        RecordSingle(channel, 0, b"x"),
        RecordFragment(channel, 0, 0, 2, b"x"),
        RecordCancel(channel, 0),
    ):
        refused(body, "carries no records")


def test_structure_is_checked_before_the_channel() -> None:
    # A malformed frame is discarded silently even on channel 0: no ERROR for it.
    assert discarded(FrameType.RECORD_FRAGMENT, b"\x00\x00\x07\x00\x00\x00\x01x") == "7.2"
    assert discarded(FrameType.RECORD_CANCEL, b"\x00\x00\x07\x00") == "5.4/8"


def test_record_single_sizes() -> None:
    for record in (b"\x00", bytes(CTX.mtu - 16)):
        body = RecordSingle(1, 0xFFFF, record)
        assert roundtrip(body) == body
    # spec rev 8, 7.2: at least one record byte, checked before the channel.
    assert discarded(FrameType.RECORD_SINGLE, b"\x01\x00\x00") == "7.2"
    assert discarded(FrameType.RECORD_SINGLE, b"\x00\x00\x00") == "7.2"
    refused(RecordSingle(1, 0, b""), "at least one byte")
    refused(RecordSingle(1, 0x10000, b""))
    refused(RecordSingle(256, 0, b""))


def test_record_fragment_index_count_and_bytes() -> None:
    for body in (
        RecordFragment(254, 0, 0, 2, b"x"),
        RecordFragment(1, 0xFFFF, 1, 2, bytes(200)),
        RecordFragment(1, 0, 0xFFFE, 0xFFFF, b"x"),
    ):
        assert roundtrip(body) == body
    for index, count, data in (
        (0, 0, b"x"),
        (0, 1, b"x"),
        (2, 2, b"x"),
        (0xFFFF, 0xFFFF, b"x"),
        (0, 2, b""),
    ):
        payload = b"\x01\x00\x00" + index.to_bytes(2, "big") + count.to_bytes(2, "big") + data
        assert discarded(FrameType.RECORD_FRAGMENT, payload) == "7.2", (index, count)
        refused(RecordFragment(1, 0, index, count, data), "spec 7.2")
    refused(RecordFragment(1, 0, 0, 0x10000, b"x"), "16 bits")
    refused(RecordFragment(1, 0, -1, 2, b"x"), "16 bits")


# --------------------------------------------------------------- RECORD_ACK


def test_record_ack_entries() -> None:
    entries = (
        AckPartial(1, 4, 8, b"\x05"),
        AckReceived(1, 2),
        AckRejected(1, 3, 0x84),
        AckRejected(200, 0xFFFF, 0x7F),  # reserved reasons are kept (spec 7.4)
        AckAccepted(0, 0),  # entry channels are checked against records by the transport
        AckPartial(1, 9, 0xFFFF, bytes(32)),
    )
    body = RecordAck(0xFFFF, entries)
    assert roundtrip(body) == body
    sixteen = RecordAck(0, (AckReceived(1, 0),) * 16)
    assert roundtrip(sixteen) == sixteen


def test_partial_held_reads_the_bitmap() -> None:
    assert AckPartial(1, 1, 0, b"\xff\x07").held() == tuple(range(11))
    assert AckPartial(1, 4, 8, b"\x05").held() == (8, 10)
    assert AckPartial(1, 4, 100, b"\x00\x80").held() == (115,)
    # Bits beyond the fragment count are kept: only the transport knows the
    # count and ignores such an entry (spec 7.4, R11).
    assert roundtrip(RecordAck(1, (AckPartial(1, 1, 0, b"\xff\xff"),))).entries[0].held()[-1] == 15


def test_record_ack_counts_status_and_bitmaps() -> None:
    received = b"\x01\x00\x02\x01"
    assert discarded(FrameType.RECORD_ACK, b"\x00\x40\x00") == "7.4"
    assert discarded(FrameType.RECORD_ACK, b"\x00\x40\x11" + received * 17) == "7.4"
    for status in (4, 7, 0x80, 0xFF):
        assert (
            discarded(FrameType.RECORD_ACK, b"\x00\x40\x01\x01\x00\x02" + bytes([status])) == "7.4"
        )
    partial = b"\x01\x00\x04\x00\x00\x08"
    assert discarded(FrameType.RECORD_ACK, b"\x00\x40\x01" + partial + b"\x00") == "7.4"
    assert discarded(FrameType.RECORD_ACK, b"\x00\x40\x01" + partial + b"\x21" + bytes(33)) == "7.4"
    # Fewer entries than the count, a cut tail, or bytes after the last entry.
    assert discarded(FrameType.RECORD_ACK, b"\x00\x40\x02" + received) == "5.4/8"
    assert discarded(FrameType.RECORD_ACK, b"\x00\x40\x01" + partial + b"\x02\x05") == "5.4/8"
    assert discarded(FrameType.RECORD_ACK, b"\x00\x40\x01\x01\x00\x03\x03") == "5.4/8"
    assert discarded(FrameType.RECORD_ACK, b"\x00\x40\x01" + received + b"\x00") == "5.4/8"


def test_record_ack_encoder_limits() -> None:
    refused(RecordAck(0, ()), "1-16")
    refused(RecordAck(0, (AckReceived(1, 0),) * 17), "1-16")
    refused(RecordAck(0, (AckPartial(1, 0, 0, b""),)), "1-32")
    refused(RecordAck(0, (AckPartial(1, 0, 0, bytes(33)),)), "1-32")
    refused(RecordAck(0x10000, (AckReceived(1, 0),)))
    refused(RecordAck(0, (AckRejected(1, 0, 256),)))
    refused(RecordAck(0, (AckAccepted(256, 0),)))
    refused(RecordAck(0, (AckPartial(1, 0, 0x10000, b"\x01"),)))


def test_record_cancel_extremes() -> None:
    body = RecordCancel(254, 0xFFFF)
    assert roundtrip(body) == body


# ----------------------------------------------------------------- DATAGRAM


def test_datagram_sizes_and_channels() -> None:
    largest = Datagram(1, bytes(CTX.mtu - 14))  # spec 7.8: 1 to MTU - 14 bytes
    assert roundtrip(largest) == largest
    over = encode_envelope(hdr(FrameType.DATAGRAM), b"\x01" + bytes(CTX.mtu - 13))
    with pytest.raises(DecodeError) as exc:
        decode_frame(over, CTX)
    assert exc.value.rule == "5.4/1"
    assert discarded(FrameType.DATAGRAM, b"\x01") == "7.8"
    # Channel 0 and 255 are never open, so the datagram is discarded without
    # an answer (spec 7.8); unlike records, it gets no ERROR.
    assert discarded(FrameType.DATAGRAM, b"\x00x") == "7.8"
    assert discarded(FrameType.DATAGRAM, b"\xffx") == "7.8"
    refused(Datagram(0, b"x"), "no datagrams")
    refused(Datagram(1, b""), "at least one byte")
    refused(Datagram(256, b"x"))


# ---------------------------------------------------------------------- QSY


def test_qsy_transition_id_zero_is_discarded_in_every_qsy_frame() -> None:
    for ftype in (
        FrameType.QSY_PROPOSE,
        FrameType.QSY_ACCEPT,
        FrameType.QSY_REJECT,
        FrameType.QSY_COMMIT,
        FrameType.QSY_COMMIT_ACK,
    ):
        payload = b"\x00\x00" + encode_body(ftype, BODIES[ftype])[2:]
        assert discarded(ftype, payload) == "12.2", ftype.name
        refused(dataclasses.replace(BODIES[ftype], transition_id=0), "nonzero")


def test_qsy_propose_candidates() -> None:
    three = QsyPropose(0xFFFF, 0xFFFF, tuple(QsyCandidate(0xFFFFFFFF, n) for n in range(3)))
    assert roundtrip(three) == three
    head = b"\x00\x01\x00\x1e"
    candidate = b"\x00\xd7\x39\xa8\x00\x03"
    assert discarded(FrameType.QSY_PROPOSE, head + b"\x00") == "12.2"
    assert discarded(FrameType.QSY_PROPOSE, head + b"\x04" + candidate * 4) == "12.2"
    assert discarded(FrameType.QSY_PROPOSE, head + b"\x02" + candidate) == "5.4/8"
    assert discarded(FrameType.QSY_PROPOSE, head + b"\x01" + candidate + b"\x00") == "5.4/8"
    refused(QsyPropose(1, 30, ()), "1-3")
    refused(QsyPropose(1, 30, (QsyCandidate(1, 1),) * 4), "1-3")
    refused(QsyPropose(1, 30, (QsyCandidate(1 << 32, 1),)))
    refused(QsyPropose(1, 0x10000, (QsyCandidate(1, 1),)))


def test_qsy_fields_keep_any_value() -> None:
    # Candidate index, reject reason and timing are checked against the
    # transaction by the QSY machine (spec 12.3, 12.4).
    for body in (
        QsyAccept(1, 0xFF),
        QsyReject(0xFFFF, 0xFF),
        QsyCommit(1, 0, 0, 0, 0),
        QsyCommit(1, 0xFF, 0xFFFF, 0xFFFF, 0xFF),
        QsyCommitAck(1, 0),
    ):
        assert roundtrip(body) == body
    refused(QsyCommit(1, 0, 0x10000, 0, 0))
    refused(QsyCommit(1, 0, 0, 0, 256))
    refused(QsyAccept(1, 256))
    refused(QsyReject(1, 256))
    refused(QsyAccept(0x10000, 0))
