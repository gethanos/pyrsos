# SPDX-License-Identifier: AGPL-3.0-or-later
"""Frame bodies and the frame codec (spec 5.4 step 8 for every frame type in 5.5).

Each body is a frozen dataclass named after its frame type, with fields in spec
order. ``decode_frame`` runs the envelope checks (``decode_envelope``, steps 1-6)
and then parses the payload with exact length checks (step 8); ``encode_frame``
is its inverse, and ``encode_frame(decode_frame(x)) == x`` for every frame the
decoder accepts, except one carrying profile ID 0x0000: spec 5.8 reserves it as
invalid, so it decodes (the session layer refuses it, decision 0009) but never
encodes (decision 0081).

Discovery bodies arrived with T1.4 (decision 0009), session bodies with T1.5
(decision 0010). A decoder never needs session or station state; the transport
calls ``decode_envelope``, its own steps 6 and 7, then ``decode_body``.

What the codec rejects and what it leaves to the state machines (decision 0009):
the codec rejects a payload it cannot parse, a count or value outside the range
its spec table states, and a code whose meaning the receiver cannot act on
(RESUME cause, RESUME_ACK status). It keeps codes whose handling does not depend
on the value (BEACON status, SESSION_REJECT reason, channel status) and unknown
capability bits, which are never in effect. The checks spec 6.4 gives to the
initiator (echoed Request ID and initiator half, offered profile, capability
subset, channel count) are not codec checks: such a SESSION_ACCEPT decodes, and
the initiator fails the setup (X-SESSION-HALF-001). In a session, the only
step 8 failure answered with ERROR is record data or a cancel on channel 0 or
255 (ERROR 0x0003, X-CHANNEL-0-001); every other one is a silent discard.
"""

from __future__ import annotations

import struct
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeAlias

from pyrsos.codec.callsign import decode_callsign, encode_callsign, valid_callsign_length
from pyrsos.codec.constants import (
    CHANNEL_CONTROL,
    CHANNEL_RESERVED,
    DATAGRAM_PAYLOAD_MIN,
    FRAGMENT_BYTES_MIN,
    FRAGMENT_COUNT_MIN,
    MAX_LINK_OFFERS,
    MAX_SETUP_CHANNELS,
    MIN_LINK_OFFERS,
    PRESENCE_TTL_MIN,
    QSY_MAX_CANDIDATES,
    QSY_MIN_CANDIDATES,
    RECORD_ACK_BITMAP_MAX_LEN,
    RECORD_ACK_BITMAP_MIN_LEN,
    RECORD_ACK_MAX_ENTRIES,
    RECORD_ACK_MIN_ENTRIES,
    RECORD_BYTES_MIN,
    SNR_MAX_DB,
    SNR_MIN_DB,
    SNR_UNKNOWN,
    TLV_MAX_VALUE_LEN,
    TRANSITION_ID_NONE,
)
from pyrsos.codec.envelopes import decode_envelope, encode_envelope
from pyrsos.codec.interface import (
    DecodeAction,
    DecodeContext,
    DecodeError,
    Frame,
    ProfileRef,
)
from pyrsos.codec.registry import (
    Capability,
    ErrorCode,
    FrameType,
    RecordStatus,
    ResumeCause,
    ResumeStatus,
)
from pyrsos.codec.tlv import (
    BeaconTlv,
    LinkProfiles,
    Tlv,
    decode_beacon_tlvs,
    decode_plain_tlvs,
    decode_profile_refs,
    encode_beacon_tlvs,
    encode_plain_tlvs,
    encode_profile_ref,
    is_app_parameter,
)

LENGTH_RULE = "5.4/8"  # truncated, overlong or trailing payload bytes

# ------------------------------------------------------------------- bodies


@dataclass(frozen=True, slots=True)
class Beacon:
    """BEACON (0x01), spec 6.1."""

    status: int  # StationStatus; unknown values display as unavailable
    capabilities: Capability
    presence_ttl: int  # seconds, nonzero
    channel_profile: int
    tlvs: tuple[BeaconTlv, ...]  # wire order; must list at least one link profile


@dataclass(frozen=True, slots=True)
class ChannelRequest:
    """One channel request of SESSION_REQUEST (spec 6.3)."""

    app: ProfileRef
    params: tuple[Tlv, ...]  # the initiator's own values (spec 6.4)


@dataclass(frozen=True, slots=True)
class SessionRequest:
    """SESSION_REQUEST (0x02), spec 6.3."""

    request_id: int  # nonzero
    initiator_half: int  # nonzero
    capabilities: Capability
    max_record: int  # bytes this station will receive
    credit: int  # initial receive credit, fragments
    link_offers: tuple[ProfileRef, ...]  # 1-8, in preference order
    channels: tuple[ChannelRequest, ...]  # 0-8, numbered 1, 2, 3 ... in this order
    tlvs: tuple[Tlv, ...]  # session TLVs; none defined in v1


@dataclass(frozen=True, slots=True)
class ChannelResult:
    """One channel result of SESSION_ACCEPT (spec 6.4)."""

    status: int  # ChannelStatus; 0 = accepted
    params: tuple[Tlv, ...]  # the responder's own values; empty unless status 0


@dataclass(frozen=True, slots=True)
class SessionAccept:
    """SESSION_ACCEPT (0x03), spec 6.4."""

    request_id: int  # echo
    session_id: int  # initiator half echoed || responder half
    capabilities: Capability  # negotiated: subset of both
    max_record: int
    credit: int
    link: ProfileRef  # the selected link profile
    channels: tuple[ChannelResult, ...]  # one per requested channel, in request order
    tlvs: tuple[Tlv, ...]  # session TLVs; none defined in v1


@dataclass(frozen=True, slots=True)
class SessionReject:
    """SESSION_REJECT (0x04), spec 6.5."""

    request_id: int
    reason: int  # SessionRejectReason
    retry_after: int  # seconds; 0 = do not retry automatically


@dataclass(frozen=True, slots=True)
class Resume:
    """RESUME (0x05), spec 8.3."""

    session_id: int
    cause: ResumeCause
    transition_id: int  # 0 for link loss; the failed QSY transition otherwise


@dataclass(frozen=True, slots=True)
class ResumeAck:
    """RESUME_ACK (0x06), spec 8.3."""

    session_id: int
    status: ResumeStatus
    credit: int


DiscoveryBody: TypeAlias = (
    Beacon | SessionRequest | SessionAccept | SessionReject | Resume | ResumeAck
)

# Fixed parts of the payloads, big-endian (spec 1).
_BEACON = struct.Struct(">BHHH")  # status, capabilities, TTL, channel profile
_REQUEST = struct.Struct(">HHHIH")  # request ID, half, capabilities, max record, credit
_ACCEPT = struct.Struct(">HIHIH")  # request ID, session ID, capabilities, max record, credit
_REJECT = struct.Struct(">HBH")  # request ID, reason, retry after
_RESUME = struct.Struct(">IBH")  # session ID, cause, transition ID
_RESUME_ACK = struct.Struct(">IBH")  # session ID, status, credit
_CHANNEL_REQUEST = struct.Struct(">HBB")  # application profile ID, version, param length
_CHANNEL_RESULT = struct.Struct(">BB")  # status, param length
_PROFILE_REF = 3  # profile ID (2), version (1)


def _reject(rule: str) -> DecodeError:
    # Discovery frames never get ERROR: it exists only in sessions (spec 8.6).
    return DecodeError(rule, DecodeAction.DISCARD)


class _Reader:
    """Exact-length reads over a payload view; running short is a step 8 reject."""

    __slots__ = ("pos", "view")

    def __init__(self, view: memoryview) -> None:
        self.view = view
        self.pos = 0

    def take(self, n: int) -> memoryview:
        if n > len(self.view) - self.pos:
            raise _reject(LENGTH_RULE)  # truncated
        out = self.view[self.pos : self.pos + n]
        self.pos += n
        return out

    def fixed(self, layout: struct.Struct) -> tuple[int, ...]:
        values: tuple[int, ...] = layout.unpack(self.take(layout.size))
        return values

    def byte(self) -> int:
        return self.take(1)[0]

    def rest(self) -> memoryview:
        return self.take(len(self.view) - self.pos)

    def end(self) -> None:
        if self.pos != len(self.view):
            raise _reject(LENGTH_RULE)  # trailing bytes


# ----------------------------------------------------------------- decoders


def _lists_a_link_profile(tlvs: tuple[BeaconTlv, ...]) -> bool:
    # spec 5.7: repeated Link profiles TLVs add to one list, which 6.1 requires
    # to name at least one profile.
    return any(isinstance(t, LinkProfiles) and t.profiles for t in tlvs)


def _decode_beacon(view: memoryview) -> Beacon:
    r = _Reader(view)
    status, caps, ttl, channel_profile = r.fixed(_BEACON)
    if ttl < PRESENCE_TTL_MIN:
        raise _reject("6.1")  # spec 6.1: presence TTL nonzero
    tlvs = decode_beacon_tlvs(r.rest())
    if not _lists_a_link_profile(tlvs):
        raise _reject("6.1")  # spec 6.1: Link profiles TLVs list at least one profile
    return Beacon(status, Capability(caps), ttl, channel_profile, tlvs)


def _decode_session_request(view: memoryview) -> SessionRequest:
    r = _Reader(view)
    request_id, half, caps, max_record, credit = r.fixed(_REQUEST)
    if request_id == 0 or half == 0:
        raise _reject("6.3")  # spec 6.3: both nonzero
    offer_count = r.byte()
    if not MIN_LINK_OFFERS <= offer_count <= MAX_LINK_OFFERS:
        raise _reject("6.3")
    offers = decode_profile_refs(r.take(offer_count * _PROFILE_REF))
    channel_count = r.byte()
    if channel_count > MAX_SETUP_CHANNELS:
        raise _reject("6.3")
    channels = []
    for _ in range(channel_count):
        app_id, version, param_len = r.fixed(_CHANNEL_REQUEST)
        params = decode_plain_tlvs(r.take(param_len), is_app_parameter)
        channels.append(ChannelRequest(ProfileRef(app_id, version), params))
    tlvs = decode_plain_tlvs(r.rest())
    return SessionRequest(
        request_id, half, Capability(caps), max_record, credit, offers, tuple(channels), tlvs
    )


def _decode_session_accept(view: memoryview) -> SessionAccept:
    r = _Reader(view)
    request_id, session_id, caps, max_record, credit = r.fixed(_ACCEPT)
    (link,) = decode_profile_refs(r.take(_PROFILE_REF))
    channel_count = r.byte()  # spec 6.4: compared with the request by the initiator
    channels = []
    for _ in range(channel_count):
        status, param_len = r.fixed(_CHANNEL_RESULT)
        if status != 0 and param_len != 0:
            raise _reject("6.4")  # spec 6.4: parameters empty unless status 0
        params = decode_plain_tlvs(r.take(param_len), is_app_parameter)
        channels.append(ChannelResult(status, params))
    tlvs = decode_plain_tlvs(r.rest())
    return SessionAccept(
        request_id,
        session_id,
        Capability(caps),
        max_record,
        credit,
        link,
        tuple(channels),
        tlvs,
    )


def _decode_session_reject(view: memoryview) -> SessionReject:
    r = _Reader(view)
    request_id, reason, retry_after = r.fixed(_REJECT)
    r.end()
    return SessionReject(request_id, reason, retry_after)


def _resume_cause_ok(cause: int, transition_id: int) -> bool:
    # spec 8.3: transition ID 0 for link loss; a QSY failure names its
    # transition, and transition IDs are nonzero (spec 8.1, 12.2).
    if cause == ResumeCause.LINK_LOSS:
        return transition_id == TRANSITION_ID_NONE
    if cause == ResumeCause.QSY_FAILURE:
        return transition_id != TRANSITION_ID_NONE
    return False  # unknown cause


def _decode_resume(view: memoryview) -> Resume:
    r = _Reader(view)
    session_id, cause, transition_id = r.fixed(_RESUME)
    r.end()
    if not _resume_cause_ok(cause, transition_id):
        raise _reject("8.3")
    return Resume(session_id, ResumeCause(cause), transition_id)


def _decode_resume_ack(view: memoryview) -> ResumeAck:
    r = _Reader(view)
    session_id, status, credit = r.fixed(_RESUME_ACK)
    r.end()
    try:
        known = ResumeStatus(status)
    except ValueError:
        raise _reject("8.3") from None  # the initiator cannot act on an unknown status
    return ResumeAck(session_id, known, credit)


# ----------------------------------------------------------------- encoders


def _u(value: int, bits: int, name: str, section: str) -> int:
    if not 0 <= value < 1 << bits:
        raise ValueError(f"{name} {value} outside {bits} bits (spec {section})")
    return value


def _params(params: tuple[Tlv, ...]) -> bytes:
    data = encode_plain_tlvs(params, is_app_parameter)
    if len(data) > TLV_MAX_VALUE_LEN:
        raise ValueError(f"parameter block of {len(data)} bytes exceeds one length byte")
    return data


def _encode_beacon(b: Beacon) -> bytes:
    if not _lists_a_link_profile(b.tlvs):
        raise ValueError("BEACON needs a Link profiles TLV listing a profile (spec 6.1)")
    fixed = (
        _u(b.status, 8, "status", "6.1"),
        _u(b.capabilities, 16, "capabilities", "5.6"),
        _u(b.presence_ttl, 16, "presence TTL", "6.1"),
        _u(b.channel_profile, 16, "channel profile", "6.1"),
    )
    if b.presence_ttl < PRESENCE_TTL_MIN:
        raise ValueError("presence TTL must be nonzero (spec 6.1)")
    return _BEACON.pack(*fixed) + encode_beacon_tlvs(b.tlvs)


def _encode_session_request(q: SessionRequest) -> bytes:
    if q.request_id == 0 or q.initiator_half == 0:
        raise ValueError("Request ID and initiator half must be nonzero (spec 6.3)")
    if not MIN_LINK_OFFERS <= len(q.link_offers) <= MAX_LINK_OFFERS:
        raise ValueError(f"{len(q.link_offers)} link offers, not 1-8 (spec 6.3)")
    if len(q.channels) > MAX_SETUP_CHANNELS:
        raise ValueError(f"{len(q.channels)} channels, not 0-8 (spec 6.3)")
    out = bytearray(
        _REQUEST.pack(
            _u(q.request_id, 16, "Request ID", "6.3"),
            _u(q.initiator_half, 16, "initiator half", "4.2"),
            _u(q.capabilities, 16, "capabilities", "5.6"),
            _u(q.max_record, 32, "maximum record size", "6.3"),
            _u(q.credit, 16, "credit", "6.3"),
        )
    )
    out.append(len(q.link_offers))
    for offer in q.link_offers:
        out += encode_profile_ref(offer)
    out.append(len(q.channels))
    for ch in q.channels:
        params = _params(ch.params)
        out += encode_profile_ref(ch.app) + bytes([len(params)]) + params
    out += encode_plain_tlvs(q.tlvs)
    return bytes(out)


def _encode_session_accept(a: SessionAccept) -> bytes:
    if len(a.channels) > 0xFF:
        raise ValueError(f"{len(a.channels)} channel results do not fit the count byte")
    out = bytearray(
        _ACCEPT.pack(
            _u(a.request_id, 16, "Request ID", "6.4"),
            _u(a.session_id, 32, "Session ID", "4.2"),
            _u(a.capabilities, 16, "capabilities", "5.6"),
            _u(a.max_record, 32, "maximum record size", "6.4"),
            _u(a.credit, 16, "credit", "6.4"),
        )
        + encode_profile_ref(a.link)
    )
    out.append(len(a.channels))
    for ch in a.channels:
        params = _params(ch.params)
        if ch.status != 0 and params:
            raise ValueError("channel parameters must be empty unless status 0 (spec 6.4)")
        out += bytes([_u(ch.status, 8, "channel status", "7.1"), len(params)]) + params
    out += encode_plain_tlvs(a.tlvs)
    return bytes(out)


def _encode_session_reject(j: SessionReject) -> bytes:
    return _REJECT.pack(
        _u(j.request_id, 16, "Request ID", "6.5"),
        _u(j.reason, 8, "reason", "6.5"),
        _u(j.retry_after, 16, "retry after", "6.5"),
    )


def _encode_resume(m: Resume) -> bytes:
    if not _resume_cause_ok(m.cause, m.transition_id):
        raise ValueError(f"transition ID {m.transition_id} invalid for {m.cause!r} (spec 8.3)")
    return _RESUME.pack(
        _u(m.session_id, 32, "Session ID", "4.2"),
        m.cause,
        _u(m.transition_id, 16, "transition ID", "8.3"),
    )


def _encode_resume_ack(k: ResumeAck) -> bytes:
    return _RESUME_ACK.pack(
        _u(k.session_id, 32, "Session ID", "4.2"),
        ResumeStatus(k.status),
        _u(k.credit, 16, "credit", "8.3"),
    )


# ======================================================= session envelope


@dataclass(frozen=True, slots=True)
class LinkProbe:
    """LINK_PROBE (0x20), spec 8.1."""

    probe_id: int
    transition_id: int  # 0 = none
    utc: int  # Unix seconds; 0 = no synchronized time


@dataclass(frozen=True, slots=True)
class LinkProbeReply:
    """LINK_PROBE_REPLY (0x21), spec 8.1."""

    probe_id: int
    transition_id: int
    utc: int
    snr_db: int | None  # signed dB in 2500 Hz; None = unknown (0x80 on the wire)
    credit: int


@dataclass(frozen=True, slots=True)
class CallsignId:
    """CALLSIGN_ID (0x22), spec 8.4."""

    callsign: str


@dataclass(frozen=True, slots=True)
class Disconnect:
    """DISCONNECT (0x23), spec 8.5."""

    reason: int  # DisconnectReason
    callsign: str  # the sender's


@dataclass(frozen=True, slots=True)
class DisconnectAck:
    """DISCONNECT_ACK (0x24), spec 8.5."""

    reason: int  # echoed


@dataclass(frozen=True, slots=True)
class Error:
    """ERROR (0x25), spec 8.6."""

    code: int  # ErrorCode
    ref_type: int  # offending frame type
    ref_sequence: int  # offending sequence number


@dataclass(frozen=True, slots=True)
class ChannelOpen:
    """CHANNEL_OPEN (0x26), spec 7.1."""

    channel: int
    app: ProfileRef
    params: tuple[Tlv, ...]  # the opener's own values


@dataclass(frozen=True, slots=True)
class ChannelOpenReply:
    """CHANNEL_OPEN_REPLY (0x27), spec 7.1."""

    channel: int
    status: int  # ChannelStatus; 0 = accepted
    params: tuple[Tlv, ...]  # the replier's own values; empty unless status 0


@dataclass(frozen=True, slots=True)
class ChannelClose:
    """CHANNEL_CLOSE (0x28), spec 7.1."""

    channel: int
    reason: int  # ChannelCloseReason


@dataclass(frozen=True, slots=True)
class RecordSingle:
    """RECORD_SINGLE (0x30), spec 7.2."""

    channel: int
    record_id: int
    record: bytes  # at least 1 byte


@dataclass(frozen=True, slots=True)
class RecordFragment:
    """RECORD_FRAGMENT (0x31), spec 7.2."""

    channel: int
    record_id: int
    index: int  # 0 to count - 1
    count: int  # 2-65535
    fragment: bytes  # at least 1 byte


@dataclass(frozen=True, slots=True)
class AckPartial:
    """RECORD_ACK entry, status 0 PARTIAL (spec 7.4)."""

    channel: int
    record_id: int
    base: int  # fragment index of bit 0
    bitmap: bytes  # 1-32 bytes; bit k (byte k / 8, bit k mod 8) = fragment base + k held

    def held(self) -> tuple[int, ...]:
        """Fragment indexes the bitmap marks as held, in ascending order."""
        return tuple(
            self.base + k for k in range(len(self.bitmap) * 8) if self.bitmap[k // 8] >> (k % 8) & 1
        )


@dataclass(frozen=True, slots=True)
class AckReceived:
    """RECORD_ACK entry, status 1 RECEIVED (spec 7.4)."""

    channel: int
    record_id: int


@dataclass(frozen=True, slots=True)
class AckAccepted:
    """RECORD_ACK entry, status 2 ACCEPTED (spec 7.4)."""

    channel: int
    record_id: int


@dataclass(frozen=True, slots=True)
class AckRejected:
    """RECORD_ACK entry, status 3 REJECTED (spec 7.4)."""

    channel: int
    record_id: int
    reason: int  # RecordRejectReason or an application reason; bit 7 = retryable


RecordAckEntry: TypeAlias = AckPartial | AckReceived | AckAccepted | AckRejected


@dataclass(frozen=True, slots=True)
class RecordAck:
    """RECORD_ACK (0x32), spec 7.4."""

    credit: int  # receive credit, fragments
    entries: tuple[RecordAckEntry, ...]  # 1-16, newest change first


@dataclass(frozen=True, slots=True)
class RecordCancel:
    """RECORD_CANCEL (0x33), spec 7.6."""

    channel: int
    record_id: int


@dataclass(frozen=True, slots=True)
class Datagram:
    """DATAGRAM (0x34), spec 7.8."""

    channel: int
    payload: bytes  # 1 to MTU - 14 bytes


@dataclass(frozen=True, slots=True)
class QsyCandidate:
    """One QSY_PROPOSE candidate (spec 12.2)."""

    dial_hz: int  # USB dial frequency
    channel_profile: int


@dataclass(frozen=True, slots=True)
class QsyPropose:
    """QSY_PROPOSE (0x40), spec 12.2."""

    transition_id: int  # nonzero
    eval_window_100ms: int
    candidates: tuple[QsyCandidate, ...]  # 1-3


@dataclass(frozen=True, slots=True)
class QsyAccept:
    """QSY_ACCEPT (0x41), spec 12.2."""

    transition_id: int
    index: int  # selected candidate


@dataclass(frozen=True, slots=True)
class QsyReject:
    """QSY_REJECT (0x42), spec 12.2."""

    transition_id: int
    reason: int  # QsyRejectReason


@dataclass(frozen=True, slots=True)
class QsyCommit:
    """QSY_COMMIT (0x43), spec 12.2."""

    transition_id: int
    index: int
    remaining_delay_100ms: int
    confirmation_window_100ms: int
    retries_remaining: int


@dataclass(frozen=True, slots=True)
class QsyCommitAck:
    """QSY_COMMIT_ACK (0x44), spec 12.2."""

    transition_id: int
    index: int


SessionBody: TypeAlias = (
    LinkProbe
    | LinkProbeReply
    | CallsignId
    | Disconnect
    | DisconnectAck
    | Error
    | ChannelOpen
    | ChannelOpenReply
    | ChannelClose
    | RecordSingle
    | RecordFragment
    | RecordAck
    | RecordCancel
    | Datagram
    | QsyPropose
    | QsyAccept
    | QsyReject
    | QsyCommit
    | QsyCommitAck
)
Body: TypeAlias = DiscoveryBody | SessionBody

_PROBE = struct.Struct(">HHI")  # probe ID, transition ID, UTC
_PROBE_REPLY = struct.Struct(">HHIbH")  # ... SNR (signed), credit
_ERROR = struct.Struct(">HBH")  # code, offending type, offending sequence
_CHANNEL_OPEN = struct.Struct(">BHB")  # channel, application profile ID, version
_CHANNEL_REPLY = struct.Struct(">BB")  # channel, status
_CHANNEL_CLOSE = struct.Struct(">BB")  # channel, reason
_RECORD_HEAD = struct.Struct(">BH")  # channel, record ID
_FRAGMENT_HEAD = struct.Struct(">BHHH")  # channel, record ID, index, count
_ACK_HEAD = struct.Struct(">HB")  # credit, entry count
_ENTRY_HEAD = struct.Struct(">BHB")  # channel, record ID, status
_PARTIAL_TAIL = struct.Struct(">HB")  # base index, bitmap length
_QSY_PROPOSE = struct.Struct(">HHB")  # transition ID, evaluation window, count
_QSY_CANDIDATE = struct.Struct(">IH")  # dial frequency, channel profile
_QSY_ID_INDEX = struct.Struct(">HB")  # transition ID, index (ACCEPT, COMMIT_ACK)
_QSY_REJECT = struct.Struct(">HB")  # transition ID, reason
_QSY_COMMIT = struct.Struct(">HBHHB")  # ..., remaining delay, window, retries


def _data_channel(channel: int) -> None:
    # spec 7.1: channel 0 carries no application data and 255 is reserved, so a
    # record frame on either is invalid whatever the session state: ERROR 0x0003
    # (X-CHANNEL-0-001). Whether another channel is open is the transport's check.
    if channel in (CHANNEL_CONTROL, CHANNEL_RESERVED):
        raise DecodeError("7.1", DecodeAction.ERROR, ErrorCode.INVALID_CHANNEL)


def _decode_link_probe(view: memoryview) -> LinkProbe:
    r = _Reader(view)
    probe_id, transition_id, utc = r.fixed(_PROBE)
    r.end()
    return LinkProbe(probe_id, transition_id, utc)


def _decode_link_probe_reply(view: memoryview) -> LinkProbeReply:
    r = _Reader(view)
    probe_id, transition_id, utc, snr, credit = r.fixed(_PROBE_REPLY)
    r.end()
    snr_db = None if snr == SNR_UNKNOWN - 0x100 else snr  # 0x80 read as signed is -128
    return LinkProbeReply(probe_id, transition_id, utc, snr_db, credit)


def _decode_callsign_field(r: _Reader) -> str:
    # spec 4.1, 8.4, 8.5: length (1), callsign. The length is checked before the
    # callsign is read; any invalid callsign is a silent discard (decision 0006).
    n = r.byte()
    if not valid_callsign_length(n):
        raise _reject("4.1")
    return decode_callsign(r.take(n))


def _decode_callsign_id(view: memoryview) -> CallsignId:
    r = _Reader(view)
    callsign = _decode_callsign_field(r)
    r.end()
    return CallsignId(callsign)


def _decode_disconnect(view: memoryview) -> Disconnect:
    r = _Reader(view)
    reason = r.byte()
    callsign = _decode_callsign_field(r)
    r.end()
    return Disconnect(reason, callsign)


def _decode_disconnect_ack(view: memoryview) -> DisconnectAck:
    r = _Reader(view)
    reason = r.byte()
    r.end()
    return DisconnectAck(reason)


def _decode_error(view: memoryview) -> Error:
    r = _Reader(view)
    code, ref_type, ref_sequence = r.fixed(_ERROR)
    r.end()
    return Error(code, ref_type, ref_sequence)


def _decode_channel_open(view: memoryview) -> ChannelOpen:
    # Any channel number decodes: an opener's number in use or out of range is
    # answered with status 5 (spec 7.1), which needs the channel table.
    r = _Reader(view)
    channel, app_id, version = r.fixed(_CHANNEL_OPEN)
    params = decode_plain_tlvs(r.rest(), is_app_parameter)
    return ChannelOpen(channel, ProfileRef(app_id, version), params)


def _decode_channel_open_reply(view: memoryview) -> ChannelOpenReply:
    r = _Reader(view)
    channel, status = r.fixed(_CHANNEL_REPLY)
    rest = r.rest()
    if status != 0 and len(rest):
        raise _reject("7.1")  # spec 7.1: parameters empty unless status 0
    return ChannelOpenReply(channel, status, decode_plain_tlvs(rest, is_app_parameter))


def _decode_channel_close(view: memoryview) -> ChannelClose:
    r = _Reader(view)
    channel, reason = r.fixed(_CHANNEL_CLOSE)
    r.end()
    return ChannelClose(channel, reason)


def _decode_record_single(view: memoryview) -> RecordSingle:
    r = _Reader(view)
    channel, record_id = r.fixed(_RECORD_HEAD)
    record = r.rest()
    if len(record) < RECORD_BYTES_MIN:
        raise _reject("7.2")  # spec 7.2: at least one record byte
    _data_channel(channel)
    return RecordSingle(channel, record_id, bytes(record))


def _fragment_ok(index: int, count: int, size: int) -> bool:
    # spec 7.2: count 2-65535, index 0 to count - 1, at least one fragment byte.
    return count >= FRAGMENT_COUNT_MIN and index < count and size >= FRAGMENT_BYTES_MIN


def _decode_record_fragment(view: memoryview) -> RecordFragment:
    r = _Reader(view)
    channel, record_id, index, count = r.fixed(_FRAGMENT_HEAD)
    rest = r.rest()
    if not _fragment_ok(index, count, len(rest)):
        raise _reject("7.2")
    _data_channel(channel)
    return RecordFragment(channel, record_id, index, count, bytes(rest))


def _decode_ack_entry(r: _Reader) -> RecordAckEntry:
    channel, record_id, status = r.fixed(_ENTRY_HEAD)
    if status == RecordStatus.PARTIAL:
        base, bitmap_len = r.fixed(_PARTIAL_TAIL)
        if not RECORD_ACK_BITMAP_MIN_LEN <= bitmap_len <= RECORD_ACK_BITMAP_MAX_LEN:
            raise _reject("7.4")
        return AckPartial(channel, record_id, base, bytes(r.take(bitmap_len)))
    if status == RecordStatus.RECEIVED:
        return AckReceived(channel, record_id)
    if status == RecordStatus.ACCEPTED:
        return AckAccepted(channel, record_id)
    if status == RecordStatus.REJECTED:
        return AckRejected(channel, record_id, r.byte())
    raise _reject("7.4")  # unknown status: its tail length is unknown too


def _decode_record_ack(view: memoryview) -> RecordAck:
    # Bitmap bits beyond the fragment count make an entry ignored (spec 7.4,
    # R11); only the transport knows the count, so the codec keeps the bits.
    r = _Reader(view)
    credit, count = r.fixed(_ACK_HEAD)
    if not RECORD_ACK_MIN_ENTRIES <= count <= RECORD_ACK_MAX_ENTRIES:
        raise _reject("7.4")
    entries = tuple(_decode_ack_entry(r) for _ in range(count))
    r.end()
    return RecordAck(credit, entries)


def _decode_record_cancel(view: memoryview) -> RecordCancel:
    r = _Reader(view)
    channel, record_id = r.fixed(_RECORD_HEAD)
    r.end()
    _data_channel(channel)
    return RecordCancel(channel, record_id)


def _decode_datagram(view: memoryview) -> Datagram:
    r = _Reader(view)
    channel = r.byte()
    payload = r.rest()
    if len(payload) < DATAGRAM_PAYLOAD_MIN:
        raise _reject("7.8")
    if channel in (CHANNEL_CONTROL, CHANNEL_RESERVED):
        raise _reject("7.8")  # spec 7.8: never open, so discarded; datagrams get no answer
    return Datagram(channel, bytes(payload))


def _decode_qsy_propose(view: memoryview) -> QsyPropose:
    r = _Reader(view)
    transition_id, window, count = r.fixed(_QSY_PROPOSE)
    if transition_id == TRANSITION_ID_NONE or not QSY_MIN_CANDIDATES <= count <= QSY_MAX_CANDIDATES:
        raise _reject("12.2")
    candidates = tuple(QsyCandidate(*r.fixed(_QSY_CANDIDATE)) for _ in range(count))
    r.end()
    return QsyPropose(transition_id, window, candidates)


def _qsy_fixed(view: memoryview, layout: struct.Struct) -> tuple[int, ...]:
    r = _Reader(view)
    values = r.fixed(layout)
    r.end()
    if values[0] == TRANSITION_ID_NONE:
        raise _reject("12.2")  # spec 12.2: transition IDs are nonzero
    return values


def _decode_qsy_accept(view: memoryview) -> QsyAccept:
    return QsyAccept(*_qsy_fixed(view, _QSY_ID_INDEX))


def _decode_qsy_reject(view: memoryview) -> QsyReject:
    return QsyReject(*_qsy_fixed(view, _QSY_REJECT))


def _decode_qsy_commit(view: memoryview) -> QsyCommit:
    return QsyCommit(*_qsy_fixed(view, _QSY_COMMIT))


def _decode_qsy_commit_ack(view: memoryview) -> QsyCommitAck:
    return QsyCommitAck(*_qsy_fixed(view, _QSY_ID_INDEX))


def _encode_link_probe(p: LinkProbe) -> bytes:
    return _PROBE.pack(
        _u(p.probe_id, 16, "probe ID", "8.1"),
        _u(p.transition_id, 16, "transition ID", "8.1"),
        _u(p.utc, 32, "UTC", "8.1"),
    )


def _encode_link_probe_reply(p: LinkProbeReply) -> bytes:
    if p.snr_db is None:
        snr = SNR_UNKNOWN - 0x100
    elif SNR_MIN_DB <= p.snr_db <= SNR_MAX_DB:
        snr = p.snr_db
    else:
        raise ValueError(f"SNR {p.snr_db} dB outside {SNR_MIN_DB} to {SNR_MAX_DB} (spec 8.1)")
    return _PROBE_REPLY.pack(
        _u(p.probe_id, 16, "probe ID", "8.1"),
        _u(p.transition_id, 16, "transition ID", "8.1"),
        _u(p.utc, 32, "UTC", "8.1"),
        snr,
        _u(p.credit, 16, "credit", "8.1"),
    )


def _callsign_field(callsign: str) -> bytes:
    raw = encode_callsign(callsign)
    return bytes([len(raw)]) + raw


def _encode_callsign_id(c: CallsignId) -> bytes:
    return _callsign_field(c.callsign)


def _encode_disconnect(d: Disconnect) -> bytes:
    return bytes([_u(d.reason, 8, "reason", "8.5")]) + _callsign_field(d.callsign)


def _encode_disconnect_ack(d: DisconnectAck) -> bytes:
    return bytes([_u(d.reason, 8, "reason", "8.5")])


def _encode_error(e: Error) -> bytes:
    return _ERROR.pack(
        _u(e.code, 16, "error code", "5.9"),
        _u(e.ref_type, 8, "offending frame type", "8.6"),
        _u(e.ref_sequence, 16, "offending sequence", "8.6"),
    )


def _encode_channel_open(c: ChannelOpen) -> bytes:
    head = bytes([_u(c.channel, 8, "channel", "7.1")]) + encode_profile_ref(c.app)
    return head + encode_plain_tlvs(c.params, is_app_parameter)


def _encode_channel_open_reply(c: ChannelOpenReply) -> bytes:
    if c.status != 0 and c.params:
        raise ValueError("channel parameters must be empty unless status 0 (spec 7.1)")
    head = _CHANNEL_REPLY.pack(
        _u(c.channel, 8, "channel", "7.1"), _u(c.status, 8, "channel status", "7.1")
    )
    return head + encode_plain_tlvs(c.params, is_app_parameter)


def _encode_channel_close(c: ChannelClose) -> bytes:
    return _CHANNEL_CLOSE.pack(_u(c.channel, 8, "channel", "7.1"), _u(c.reason, 8, "reason", "7.1"))


def _record_head(channel: int, record_id: int) -> bytes:
    if channel in (CHANNEL_CONTROL, CHANNEL_RESERVED):
        raise ValueError(f"channel {channel} carries no records (spec 7.1)")
    return _RECORD_HEAD.pack(
        _u(channel, 8, "channel", "7.1"), _u(record_id, 16, "record ID", "7.2")
    )


def _encode_record_single(s: RecordSingle) -> bytes:
    if len(s.record) < RECORD_BYTES_MIN:
        raise ValueError("a RECORD_SINGLE carries at least one byte (spec 7.2)")
    return _record_head(s.channel, s.record_id) + s.record


def _encode_record_fragment(f: RecordFragment) -> bytes:
    _u(f.index, 16, "fragment index", "7.2")
    _u(f.count, 16, "fragment count", "7.2")
    if not _fragment_ok(f.index, f.count, len(f.fragment)):
        raise ValueError(f"fragment {f.index} of {f.count} with {len(f.fragment)} bytes (spec 7.2)")
    head = _record_head(f.channel, f.record_id)
    return head + f.index.to_bytes(2, "big") + f.count.to_bytes(2, "big") + f.fragment


def _encode_ack_entry(e: RecordAckEntry) -> bytes:
    channel = _u(e.channel, 8, "channel", "7.4")
    record_id = _u(e.record_id, 16, "record ID", "7.4")
    if isinstance(e, AckPartial):
        n = len(e.bitmap)
        if not RECORD_ACK_BITMAP_MIN_LEN <= n <= RECORD_ACK_BITMAP_MAX_LEN:
            raise ValueError(f"bitmap of {n} bytes, not 1-32 (spec 7.4)")
        head = _ENTRY_HEAD.pack(channel, record_id, RecordStatus.PARTIAL)
        return head + _PARTIAL_TAIL.pack(_u(e.base, 16, "base index", "7.4"), n) + e.bitmap
    if isinstance(e, AckRejected):
        head = _ENTRY_HEAD.pack(channel, record_id, RecordStatus.REJECTED)
        return head + bytes([_u(e.reason, 8, "reject reason", "7.4")])
    status = RecordStatus.RECEIVED if isinstance(e, AckReceived) else RecordStatus.ACCEPTED
    return _ENTRY_HEAD.pack(channel, record_id, status)


def _encode_record_ack(a: RecordAck) -> bytes:
    n = len(a.entries)
    if not RECORD_ACK_MIN_ENTRIES <= n <= RECORD_ACK_MAX_ENTRIES:
        raise ValueError(f"{n} RECORD_ACK entries, not 1-16 (spec 7.4)")
    head = _ACK_HEAD.pack(_u(a.credit, 16, "credit", "7.4"), n)
    return head + b"".join(_encode_ack_entry(e) for e in a.entries)


def _encode_record_cancel(c: RecordCancel) -> bytes:
    return _record_head(c.channel, c.record_id)


def _encode_datagram(d: Datagram) -> bytes:
    if d.channel in (CHANNEL_CONTROL, CHANNEL_RESERVED):
        raise ValueError(f"channel {d.channel} carries no datagrams (spec 7.1, 7.8)")
    if len(d.payload) < DATAGRAM_PAYLOAD_MIN:
        raise ValueError("a datagram carries at least one byte (spec 7.8)")
    return bytes([_u(d.channel, 8, "channel", "7.8")]) + d.payload


def _transition_id(value: int) -> int:
    if value == TRANSITION_ID_NONE:
        raise ValueError("QSY transition IDs are nonzero (spec 12.2)")
    return _u(value, 16, "transition ID", "12.2")


def _encode_qsy_propose(q: QsyPropose) -> bytes:
    n = len(q.candidates)
    if not QSY_MIN_CANDIDATES <= n <= QSY_MAX_CANDIDATES:
        raise ValueError(f"{n} QSY candidates, not 1-3 (spec 12.2)")
    head = _QSY_PROPOSE.pack(
        _transition_id(q.transition_id), _u(q.eval_window_100ms, 16, "window", "12.2"), n
    )
    return head + b"".join(
        _QSY_CANDIDATE.pack(
            _u(c.dial_hz, 32, "dial frequency", "12.2"),
            _u(c.channel_profile, 16, "channel profile", "12.2"),
        )
        for c in q.candidates
    )


def _encode_qsy_accept(q: QsyAccept) -> bytes:
    return _QSY_ID_INDEX.pack(_transition_id(q.transition_id), _u(q.index, 8, "index", "12.2"))


def _encode_qsy_reject(q: QsyReject) -> bytes:
    return _QSY_REJECT.pack(_transition_id(q.transition_id), _u(q.reason, 8, "reason", "12.2"))


def _encode_qsy_commit(q: QsyCommit) -> bytes:
    return _QSY_COMMIT.pack(
        _transition_id(q.transition_id),
        _u(q.index, 8, "index", "12.2"),
        _u(q.remaining_delay_100ms, 16, "remaining delay", "12.2"),
        _u(q.confirmation_window_100ms, 16, "confirmation window", "12.2"),
        _u(q.retries_remaining, 8, "retries remaining", "12.2"),
    )


def _encode_qsy_commit_ack(q: QsyCommitAck) -> bytes:
    return _QSY_ID_INDEX.pack(_transition_id(q.transition_id), _u(q.index, 8, "index", "12.2"))


# ------------------------------------------------------------------ dispatch

_Decoder: TypeAlias = Callable[[memoryview], Body]
_Encoder: TypeAlias = Callable[[object], bytes]

_BODIES: dict[FrameType, tuple[type, _Decoder, _Encoder]] = {}


def _register[B](
    ftype: FrameType, cls: type[B], dec: Callable[[memoryview], B], enc: Callable[[B], bytes]
) -> None:
    _BODIES[ftype] = (cls, dec, enc)  # type: ignore[assignment]


_register(FrameType.BEACON, Beacon, _decode_beacon, _encode_beacon)
_register(
    FrameType.SESSION_REQUEST, SessionRequest, _decode_session_request, _encode_session_request
)
_register(FrameType.SESSION_ACCEPT, SessionAccept, _decode_session_accept, _encode_session_accept)
_register(FrameType.SESSION_REJECT, SessionReject, _decode_session_reject, _encode_session_reject)
_register(FrameType.RESUME, Resume, _decode_resume, _encode_resume)
_register(FrameType.RESUME_ACK, ResumeAck, _decode_resume_ack, _encode_resume_ack)
_register(FrameType.LINK_PROBE, LinkProbe, _decode_link_probe, _encode_link_probe)
_register(
    FrameType.LINK_PROBE_REPLY, LinkProbeReply, _decode_link_probe_reply, _encode_link_probe_reply
)
_register(FrameType.CALLSIGN_ID, CallsignId, _decode_callsign_id, _encode_callsign_id)
_register(FrameType.DISCONNECT, Disconnect, _decode_disconnect, _encode_disconnect)
_register(FrameType.DISCONNECT_ACK, DisconnectAck, _decode_disconnect_ack, _encode_disconnect_ack)
_register(FrameType.ERROR, Error, _decode_error, _encode_error)
_register(FrameType.CHANNEL_OPEN, ChannelOpen, _decode_channel_open, _encode_channel_open)
_register(
    FrameType.CHANNEL_OPEN_REPLY,
    ChannelOpenReply,
    _decode_channel_open_reply,
    _encode_channel_open_reply,
)
_register(FrameType.CHANNEL_CLOSE, ChannelClose, _decode_channel_close, _encode_channel_close)
_register(FrameType.RECORD_SINGLE, RecordSingle, _decode_record_single, _encode_record_single)
_register(
    FrameType.RECORD_FRAGMENT, RecordFragment, _decode_record_fragment, _encode_record_fragment
)
_register(FrameType.RECORD_ACK, RecordAck, _decode_record_ack, _encode_record_ack)
_register(FrameType.RECORD_CANCEL, RecordCancel, _decode_record_cancel, _encode_record_cancel)
_register(FrameType.DATAGRAM, Datagram, _decode_datagram, _encode_datagram)
_register(FrameType.QSY_PROPOSE, QsyPropose, _decode_qsy_propose, _encode_qsy_propose)
_register(FrameType.QSY_ACCEPT, QsyAccept, _decode_qsy_accept, _encode_qsy_accept)
_register(FrameType.QSY_REJECT, QsyReject, _decode_qsy_reject, _encode_qsy_reject)
_register(FrameType.QSY_COMMIT, QsyCommit, _decode_qsy_commit, _encode_qsy_commit)
_register(FrameType.QSY_COMMIT_ACK, QsyCommitAck, _decode_qsy_commit_ack, _encode_qsy_commit_ack)


def _entry(ftype: int) -> tuple[type, _Decoder, _Encoder] | None:
    try:
        known = FrameType(ftype)
    except ValueError:
        return None
    return _BODIES[known]  # every FrameType has a body


def decode_body(ftype: int, payload: memoryview) -> Body:
    """The body of a frame of type ``ftype`` (spec 5.4 step 8); raises DecodeError.

    The transport calls this after its own steps 6 and 7 (Session ID, DIR,
    anti-replay) on the ``RawFrame`` from ``decode_envelope``, so it still holds
    the header when a DecodeError asks it to send ERROR (decision 0010).
    """
    entry = _entry(ftype)
    if entry is None:
        raise _reject("5.4/4")  # decode_envelope never passes an unknown type
    return entry[1](payload)


def encode_body(ftype: int, body: object) -> bytes:
    """The payload bytes of ``body``; raises ValueError if it is not a valid ``ftype`` body."""
    entry = _entry(ftype)
    if entry is None:
        raise ValueError(f"unknown frame type 0x{ftype:02X} (spec 5.5)")
    cls, _dec, enc = entry
    if type(body) is not cls:
        raise ValueError(f"{FrameType(ftype).name} needs a {cls.__name__} body, not {body!r}")
    return enc(body)


def decode_frame(data: bytes, ctx: DecodeContext) -> Frame:
    """Steps 1-6 and 8 of spec 5.4 (Guide 6.2); raises DecodeError."""
    raw = decode_envelope(data, ctx)
    return Frame(raw.header, decode_body(raw.header.type, raw.payload))


def encode_frame(frame: Frame) -> bytes:
    """The complete frame; raises ValueError for a frame the decoder would reject."""
    return encode_envelope(frame.header, encode_body(frame.header.type, frame.body))


class FrameCodec:
    """The Guide 6.2 ``Codec`` contract over ``encode_frame`` and ``decode_frame``."""

    def encode(self, frame: Frame) -> bytes:
        return encode_frame(frame)

    def decode(self, data: bytes, ctx: DecodeContext) -> Frame:
        return decode_frame(data, ctx)
