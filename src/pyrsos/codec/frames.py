# SPDX-License-Identifier: AGPL-3.0-or-later
"""Frame bodies and the frame codec (spec 5.4 step 8, 6.1, 6.3-6.5, 8.3).

Each body is a frozen dataclass named after its frame type, with fields in spec
order. ``decode_frame`` runs the envelope checks (``decode_envelope``, steps 1-6)
and then parses the payload with exact length checks (step 8); ``encode_frame``
is its inverse, and ``encode_frame(decode_frame(x)) == x`` for every frame the
decoder accepts.

T1.4 covers the discovery-envelope frames. The session-envelope bodies arrive
with T1.5; until then their types raise NotImplementedError here.

What the codec rejects and what it leaves to the state machines (decision 0008):
the codec rejects a payload it cannot parse, a count or value outside the range
its spec table states, and a code whose meaning the receiver cannot act on
(RESUME cause, RESUME_ACK status). It keeps codes whose handling does not depend
on the value (BEACON status, SESSION_REJECT reason, channel status) and unknown
capability bits, which are never in effect. The checks spec 6.4 gives to the
initiator (echoed Request ID and initiator half, offered profile, capability
subset, channel count) are not codec checks: such a SESSION_ACCEPT decodes, and
the initiator fails the setup (X-SESSION-HALF-001).
"""

from __future__ import annotations

import struct
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeAlias

from pyrsos.codec.constants import (
    MAX_LINK_OFFERS,
    MAX_SETUP_CHANNELS,
    MIN_LINK_OFFERS,
    PRESENCE_TTL_MIN,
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
from pyrsos.codec.registry import Capability, FrameType, ResumeCause, ResumeStatus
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
    tlvs: tuple[BeaconTlv, ...]  # wire order; the Link profiles TLV is mandatory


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


def _decode_beacon(view: memoryview) -> Beacon:
    r = _Reader(view)
    status, caps, ttl, channel_profile = r.fixed(_BEACON)
    if ttl < PRESENCE_TTL_MIN:
        raise _reject("6.1")  # spec 6.1: presence TTL nonzero
    tlvs = decode_beacon_tlvs(r.rest())
    if not any(isinstance(t, LinkProfiles) for t in tlvs):
        raise _reject("6.1")  # spec 6.1: the Link profiles TLV MUST be present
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
    if not any(isinstance(t, LinkProfiles) for t in b.tlvs):
        raise ValueError("BEACON needs a Link profiles TLV (spec 6.1)")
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


# ------------------------------------------------------------------ dispatch

_Decoder: TypeAlias = Callable[[memoryview], object]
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


def _entry(ftype: int) -> tuple[type, _Decoder, _Encoder]:
    try:
        return _BODIES[FrameType(ftype)]
    except (KeyError, ValueError):
        raise NotImplementedError(f"frame type 0x{ftype:02X}: body codec arrives in T1.5") from None


def decode_body(ftype: int, payload: memoryview) -> object:
    """The body of a frame of type ``ftype`` (spec 5.4 step 8); raises DecodeError."""
    return _entry(ftype)[1](payload)


def encode_body(ftype: int, body: object) -> bytes:
    """The payload bytes of ``body``; raises ValueError if it is not a valid ``ftype`` body."""
    cls, _dec, enc = _entry(ftype)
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
