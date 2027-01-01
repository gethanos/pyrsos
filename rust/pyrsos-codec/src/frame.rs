// SPDX-License-Identifier: AGPL-3.0-or-later
//! Frames of spec 5 to 8 and 12: the two envelopes, every body, and the
//! validation order of spec 5.4 (steps 1 to 6 and 8; the steps that need
//! session or station state belong to the transport).

use crate::callsign;
use crate::crc32c::crc32c;

pub const VERSION: u8 = 0x01;
const DISCOVERY_FIXED: usize = 7; // version, type, flags, sequence (2), two lengths
const SESSION_FIXED: usize = 9; // version, type, flags, Session ID (4), sequence (2)
const CRC_LEN: usize = 4;

pub mod ftype {
    pub const BEACON: u8 = 0x01;
    pub const SESSION_REQUEST: u8 = 0x02;
    pub const SESSION_ACCEPT: u8 = 0x03;
    pub const SESSION_REJECT: u8 = 0x04;
    pub const RESUME: u8 = 0x05;
    pub const RESUME_ACK: u8 = 0x06;
    pub const LINK_PROBE: u8 = 0x20;
    pub const LINK_PROBE_REPLY: u8 = 0x21;
    pub const CALLSIGN_ID: u8 = 0x22;
    pub const DISCONNECT: u8 = 0x23;
    pub const DISCONNECT_ACK: u8 = 0x24;
    pub const ERROR: u8 = 0x25;
    pub const CHANNEL_OPEN: u8 = 0x26;
    pub const CHANNEL_OPEN_REPLY: u8 = 0x27;
    pub const CHANNEL_CLOSE: u8 = 0x28;
    pub const RECORD_SINGLE: u8 = 0x30;
    pub const RECORD_FRAGMENT: u8 = 0x31;
    pub const RECORD_ACK: u8 = 0x32;
    pub const RECORD_CANCEL: u8 = 0x33;
    pub const DATAGRAM: u8 = 0x34;
    pub const QSY_PROPOSE: u8 = 0x40;
    pub const QSY_ACCEPT: u8 = 0x41;
    pub const QSY_REJECT: u8 = 0x42;
    pub const QSY_COMMIT: u8 = 0x43;
    pub const QSY_COMMIT_ACK: u8 = 0x44;
}

/// What the receiver does with a frame that fails validation.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Action {
    Discard,
    /// Discard and send ERROR with this code (spec 8.6).
    Error(u16),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DecodeError {
    pub action: Action,
    /// The spec rule broken, as "4.1" or "5.4 step 2".
    pub rule: &'static str,
    pub detail: String,
}

fn discard<T>(rule: &'static str, detail: impl Into<String>) -> Result<T, DecodeError> {
    Err(DecodeError {
        action: Action::Discard,
        rule,
        detail: detail.into(),
    })
}

/// Limits of the link profile in use (spec 5.4 step 1, 11.1).
#[derive(Debug, Clone, Copy)]
pub struct Context {
    pub mtu: usize,
    pub discovery_max: usize,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ProfileRef {
    pub id: u16,
    pub version: u8,
}

/// A TLV kept as it was on the wire, so unknown optional ones re-encode exactly.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Tlv {
    pub kind: u8,
    pub value: Vec<u8>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ChannelRequest {
    pub app: ProfileRef,
    pub params: Vec<Tlv>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ChannelResult {
    pub status: u8,
    pub params: Vec<Tlv>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum AckStatus {
    Partial { base: u16, bitmap: Vec<u8> },
    Received,
    Accepted,
    Rejected(u8),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AckEntry {
    pub channel: u8,
    pub record_id: u16,
    pub status: AckStatus,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Candidate {
    pub dial_hz: u32,
    pub channel_profile: u16,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Header {
    Discovery {
        ftype: u8,
        sequence: u16,
        source: String,
        destination: Option<String>,
    },
    Session {
        ftype: u8,
        session_id: u32,
        sequence: u16,
        dir_responder: bool,
        poll: bool,
        packed: bool,
    },
}

impl Header {
    pub fn ftype(&self) -> u8 {
        match self {
            Header::Discovery { ftype, .. } | Header::Session { ftype, .. } => *ftype,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Body {
    Beacon {
        status: u8,
        capabilities: u16,
        presence_ttl: u16,
        channel_profile: u16,
        tlvs: Vec<Tlv>,
    },
    SessionRequest {
        request_id: u16,
        initiator_half: u16,
        capabilities: u16,
        max_record: u32,
        credit: u16,
        link_offers: Vec<ProfileRef>,
        channels: Vec<ChannelRequest>,
        tlvs: Vec<Tlv>,
    },
    SessionAccept {
        request_id: u16,
        session_id: u32,
        capabilities: u16,
        max_record: u32,
        credit: u16,
        link: ProfileRef,
        channels: Vec<ChannelResult>,
        tlvs: Vec<Tlv>,
    },
    SessionReject {
        request_id: u16,
        reason: u8,
        retry_after: u16,
    },
    Resume {
        session_id: u32,
        cause: u8,
        transition_id: u16,
    },
    ResumeAck {
        session_id: u32,
        status: u8,
        credit: u16,
    },
    LinkProbe {
        probe_id: u16,
        transition_id: u16,
        utc: u32,
    },
    LinkProbeReply {
        probe_id: u16,
        transition_id: u16,
        utc: u32,
        snr_db: Option<i8>,
        credit: u16,
    },
    CallsignId {
        callsign: String,
    },
    Disconnect {
        reason: u8,
        callsign: String,
    },
    DisconnectAck {
        reason: u8,
    },
    Error {
        code: u16,
        ref_type: u8,
        ref_sequence: u16,
    },
    ChannelOpen {
        channel: u8,
        app: ProfileRef,
        params: Vec<Tlv>,
    },
    ChannelOpenReply {
        channel: u8,
        status: u8,
        params: Vec<Tlv>,
    },
    ChannelClose {
        channel: u8,
        reason: u8,
    },
    RecordSingle {
        channel: u8,
        record_id: u16,
        record: Vec<u8>,
    },
    RecordFragment {
        channel: u8,
        record_id: u16,
        index: u16,
        count: u16,
        fragment: Vec<u8>,
    },
    RecordAck {
        credit: u16,
        entries: Vec<AckEntry>,
    },
    RecordCancel {
        channel: u8,
        record_id: u16,
    },
    Datagram {
        channel: u8,
        payload: Vec<u8>,
    },
    QsyPropose {
        transition_id: u16,
        eval_window: u16,
        candidates: Vec<Candidate>,
    },
    QsyAccept {
        transition_id: u16,
        index: u8,
    },
    QsyReject {
        transition_id: u16,
        reason: u8,
    },
    QsyCommit {
        transition_id: u16,
        index: u8,
        remaining_delay: u16,
        confirmation_window: u16,
        retries_remaining: u8,
    },
    QsyCommitAck {
        transition_id: u16,
        index: u8,
    },
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Frame {
    pub header: Header,
    pub body: Body,
}

fn is_discovery_type(t: u8) -> bool {
    (ftype::BEACON..=ftype::RESUME_ACK).contains(&t)
}

fn is_session_type(t: u8) -> bool {
    (ftype::LINK_PROBE..=ftype::CHANNEL_CLOSE).contains(&t)
        || (ftype::RECORD_SINGLE..=ftype::DATAGRAM).contains(&t)
        || (ftype::QSY_PROPOSE..=ftype::QSY_COMMIT_ACK).contains(&t)
}

// ------------------------------------------------------------------ reading

struct Reader<'a> {
    data: &'a [u8],
    pos: usize,
}

impl<'a> Reader<'a> {
    fn new(data: &'a [u8]) -> Self {
        Reader { data, pos: 0 }
    }
    fn take(&mut self, n: usize) -> Result<&'a [u8], DecodeError> {
        if self.data.len() - self.pos < n {
            return discard("5.4 step 8", "truncated payload");
        }
        let out = &self.data[self.pos..self.pos + n];
        self.pos += n;
        Ok(out)
    }
    fn u8(&mut self) -> Result<u8, DecodeError> {
        Ok(self.take(1)?[0])
    }
    fn u16(&mut self) -> Result<u16, DecodeError> {
        let b = self.take(2)?;
        Ok(u16::from_be_bytes([b[0], b[1]]))
    }
    fn u32(&mut self) -> Result<u32, DecodeError> {
        let b = self.take(4)?;
        Ok(u32::from_be_bytes([b[0], b[1], b[2], b[3]]))
    }
    fn rest(&mut self) -> &'a [u8] {
        let out = &self.data[self.pos..];
        self.pos = self.data.len();
        out
    }
    fn left(&self) -> usize {
        self.data.len() - self.pos
    }
    fn end(&self) -> Result<(), DecodeError> {
        if self.left() != 0 {
            return discard("5.4 step 8", "trailing bytes");
        }
        Ok(())
    }
    fn profile(&mut self) -> Result<ProfileRef, DecodeError> {
        Ok(ProfileRef {
            id: self.u16()?,
            version: self.u8()?,
        })
    }
}

/// Where a TLV list sits decides which base types are known there (spec 5.7).
#[derive(Clone, Copy, PartialEq, Eq)]
enum TlvPlace {
    Beacon,
    ChannelParams,
    Session,
}

fn known(place: TlvPlace, base: u8) -> bool {
    match place {
        TlvPlace::Beacon => matches!(base, 0x01..=0x03),
        TlvPlace::ChannelParams => (0x10..=0x3F).contains(&base),
        TlvPlace::Session => false, // none defined in v1
    }
}

fn read_tlvs(bytes: &[u8], place: TlvPlace) -> Result<Vec<Tlv>, DecodeError> {
    let mut r = Reader::new(bytes);
    let mut out = Vec::new();
    while r.left() > 0 {
        if r.left() < 2 {
            return discard("5.7", "TLV header runs past the payload");
        }
        let kind = r.u8()?;
        let len = r.u8()? as usize;
        if r.left() < len {
            return discard("5.7", "TLV value runs past the payload");
        }
        let value = r.take(len)?.to_vec();
        let base = kind & 0x7F;
        if known(place, base) {
            if place == TlvPlace::Beacon {
                check_beacon_tlv(base, &value)?;
            }
        } else if kind & 0x80 != 0 {
            return discard("5.7", format!("unknown critical TLV {kind:#04x}"));
        }
        out.push(Tlv { kind, value });
    }
    Ok(out)
}

fn check_beacon_tlv(base: u8, value: &[u8]) -> Result<(), DecodeError> {
    match base {
        0x01 if !valid_locator(value) => discard("5.7", "invalid Maidenhead locator"),
        0x02 | 0x03 if value.len() % 3 != 0 => discard("5.7", "profile list not a multiple of 3"),
        _ => Ok(()),
    }
}

/// Spec 5.7: 4, 6, 8 or 10 uppercase characters: fields A-R, squares 0-9,
/// subsquares A-X, then alternating 0-9 and A-X.
pub fn valid_locator(v: &[u8]) -> bool {
    if ![4, 6, 8, 10].contains(&v.len()) {
        return false;
    }
    v.iter().enumerate().all(|(i, &c)| match i {
        0 | 1 => (b'A'..=b'R').contains(&c),
        _ if (i / 2) % 2 == 1 => c.is_ascii_digit(),
        _ => (b'A'..=b'X').contains(&c),
    })
}

fn read_callsign(r: &mut Reader, rule: &'static str) -> Result<String, DecodeError> {
    let len = r.u8()? as usize;
    let raw = r.take(len)?;
    if !callsign::is_valid(raw) {
        return discard(rule, "invalid callsign");
    }
    Ok(String::from_utf8(raw.to_vec()).expect("ASCII"))
}

fn check_record_channel(channel: u8) -> Result<(), DecodeError> {
    if channel == 0 || channel == 255 {
        return Err(DecodeError {
            action: Action::Error(0x0003),
            rule: "7.1",
            detail: format!("record frame on channel {channel}"),
        });
    }
    Ok(())
}

/// Decodes and validates one frame (spec 5.4 steps 1 to 6 and 8).
pub fn decode(data: &[u8], ctx: &Context) -> Result<Frame, DecodeError> {
    // Step 1: length, once the envelope is known from the type byte.
    if data.len() < 2 {
        return discard("5.4 step 1", "shorter than any envelope");
    }
    let t = data[1];
    let discovery = t < 0x20;
    let (fixed, max) = if discovery {
        (DISCOVERY_FIXED, ctx.discovery_max)
    } else {
        (SESSION_FIXED, ctx.mtu)
    };
    if data.len() < fixed + CRC_LEN || data.len() > max {
        return discard(
            "5.4 step 1",
            format!("length {} outside envelope limits", data.len()),
        );
    }
    // Step 2: CRC over everything before it.
    let (content, crc) = data.split_at(data.len() - CRC_LEN);
    if crc32c(content) != u32::from_be_bytes([crc[0], crc[1], crc[2], crc[3]]) {
        return discard("5.4 step 2", "bad CRC");
    }
    // Step 3: version.
    if content[0] != VERSION {
        return discard("5.4 step 3", "unknown version");
    }
    // Step 4: known type for its envelope range.
    if !(if discovery {
        is_discovery_type(t)
    } else {
        is_session_type(t)
    }) {
        return discard("5.4 step 4", format!("unknown type {t:#04x}"));
    }
    // Step 5: reserved flag bits.
    let flags = content[2];
    // PACKED is for record data only.
    let reserved = if discovery {
        0xFF
    } else if matches!(t, ftype::RECORD_SINGLE | ftype::RECORD_FRAGMENT) {
        0xF8
    } else {
        0xFC
    };
    if flags & reserved != 0 {
        return discard("5.4 step 5", "reserved flag bit set");
    }
    let mut r = Reader::new(content);
    r.take(3)?;
    let header = if discovery {
        // Step 6 (codec part): callsign lengths and representation.
        let sequence = r.u16()?;
        let src_len = r.u8()? as usize;
        let dst_len = r.u8()? as usize;
        if !(1..=12).contains(&src_len) || dst_len > 12 {
            return discard("4.1", "callsign length out of range");
        }
        if r.left() < src_len + dst_len {
            return discard("5.4 step 1", "callsigns run past the frame");
        }
        let src = r.take(src_len)?;
        let dst = r.take(dst_len)?;
        if !callsign::is_valid(src) || (dst_len > 0 && !callsign::is_valid(dst)) {
            return discard("4.1", "invalid callsign");
        }
        if dst_len == 0 && t != ftype::BEACON {
            return discard("5.1", "broadcast is allowed only for BEACON");
        }
        Header::Discovery {
            ftype: t,
            sequence,
            source: String::from_utf8(src.to_vec()).expect("ASCII"),
            destination: (dst_len > 0).then(|| String::from_utf8(dst.to_vec()).expect("ASCII")),
        }
    } else {
        let session_id = r.u32()?;
        let sequence = r.u16()?;
        Header::Session {
            ftype: t,
            session_id,
            sequence,
            dir_responder: flags & 0x01 != 0,
            poll: flags & 0x02 != 0,
            packed: flags & 0x04 != 0,
        }
    };
    // Step 8: the payload.
    let body = decode_body(t, &mut Reader::new(r.rest()))?;
    Ok(Frame { header, body })
}

fn decode_body(t: u8, r: &mut Reader) -> Result<Body, DecodeError> {
    let body = match t {
        ftype::BEACON => {
            let status = r.u8()?;
            let capabilities = r.u16()?;
            let presence_ttl = r.u16()?;
            let channel_profile = r.u16()?;
            if presence_ttl == 0 {
                return discard("6.1", "presence TTL 0");
            }
            let tlvs = read_tlvs(r.rest(), TlvPlace::Beacon)?;
            let profiles: usize = tlvs
                .iter()
                .filter(|t| t.kind & 0x7F == 0x02)
                .map(|t| t.value.len() / 3)
                .sum();
            if profiles == 0 {
                return discard("6.1", "no link profile listed");
            }
            Body::Beacon {
                status,
                capabilities,
                presence_ttl,
                channel_profile,
                tlvs,
            }
        }
        ftype::SESSION_REQUEST => {
            let request_id = r.u16()?;
            let initiator_half = r.u16()?;
            if request_id == 0 || initiator_half == 0 {
                return discard("6.3", "request ID or initiator half is zero");
            }
            let capabilities = r.u16()?;
            let max_record = r.u32()?;
            let credit = r.u16()?;
            let offers = r.u8()?;
            if !(1..=8).contains(&offers) {
                return discard("6.3", "link offer count outside 1 to 8");
            }
            let link_offers = (0..offers)
                .map(|_| r.profile())
                .collect::<Result<Vec<_>, _>>()?;
            let count = r.u8()?;
            if count > 8 {
                return discard("6.3", "channel count above 8");
            }
            let mut channels = Vec::new();
            for _ in 0..count {
                let app = r.profile()?;
                let len = r.u8()? as usize;
                let params = read_tlvs(r.take(len)?, TlvPlace::ChannelParams)?;
                channels.push(ChannelRequest { app, params });
            }
            let tlvs = read_tlvs(r.rest(), TlvPlace::Session)?;
            Body::SessionRequest {
                request_id,
                initiator_half,
                capabilities,
                max_record,
                credit,
                link_offers,
                channels,
                tlvs,
            }
        }
        ftype::SESSION_ACCEPT => {
            // The echoed and chosen values are the initiator's to verify (6.4).
            let request_id = r.u16()?;
            let session_id = r.u32()?;
            let capabilities = r.u16()?;
            let max_record = r.u32()?;
            let credit = r.u16()?;
            let link = r.profile()?;
            let count = r.u8()?;
            let mut channels = Vec::new();
            for _ in 0..count {
                let status = r.u8()?;
                let len = r.u8()? as usize;
                if status != 0 && len != 0 {
                    return discard("6.4", "parameters with a refused channel");
                }
                let params = read_tlvs(r.take(len)?, TlvPlace::ChannelParams)?;
                channels.push(ChannelResult { status, params });
            }
            let tlvs = read_tlvs(r.rest(), TlvPlace::Session)?;
            Body::SessionAccept {
                request_id,
                session_id,
                capabilities,
                max_record,
                credit,
                link,
                channels,
                tlvs,
            }
        }
        ftype::SESSION_REJECT => Body::SessionReject {
            request_id: r.u16()?,
            reason: r.u8()?,
            retry_after: r.u16()?,
        },
        ftype::RESUME => {
            let session_id = r.u32()?;
            let cause = r.u8()?;
            let transition_id = r.u16()?;
            let fits =
                matches!((cause, transition_id), (0, 0)) || (cause == 1 && transition_id != 0);
            if !fits {
                return discard("8.3", "cause and transition ID do not fit");
            }
            Body::Resume {
                session_id,
                cause,
                transition_id,
            }
        }
        ftype::RESUME_ACK => {
            let session_id = r.u32()?;
            let status = r.u8()?;
            if status > 2 {
                return discard("8.3", "unassigned RESUME_ACK status");
            }
            Body::ResumeAck {
                session_id,
                status,
                credit: r.u16()?,
            }
        }
        ftype::LINK_PROBE => Body::LinkProbe {
            probe_id: r.u16()?,
            transition_id: r.u16()?,
            utc: r.u32()?,
        },
        ftype::LINK_PROBE_REPLY => {
            let probe_id = r.u16()?;
            let transition_id = r.u16()?;
            let utc = r.u32()?;
            let snr = r.u8()?;
            let snr_db = (snr != 0x80).then_some(snr as i8);
            Body::LinkProbeReply {
                probe_id,
                transition_id,
                utc,
                snr_db,
                credit: r.u16()?,
            }
        }
        ftype::CALLSIGN_ID => Body::CallsignId {
            callsign: read_callsign(r, "4.1")?,
        },
        ftype::DISCONNECT => {
            let reason = r.u8()?;
            Body::Disconnect {
                reason,
                callsign: read_callsign(r, "4.1")?,
            }
        }
        ftype::DISCONNECT_ACK => Body::DisconnectAck { reason: r.u8()? },
        ftype::ERROR => Body::Error {
            code: r.u16()?,
            ref_type: r.u8()?,
            ref_sequence: r.u16()?,
        },
        ftype::CHANNEL_OPEN => {
            let channel = r.u8()?;
            let app = r.profile()?;
            let params = read_tlvs(r.rest(), TlvPlace::ChannelParams)?;
            Body::ChannelOpen {
                channel,
                app,
                params,
            }
        }
        ftype::CHANNEL_OPEN_REPLY => {
            let channel = r.u8()?;
            let status = r.u8()?;
            let rest = r.rest();
            if status != 0 && !rest.is_empty() {
                return discard("7.1", "parameters with a refused channel");
            }
            let params = read_tlvs(rest, TlvPlace::ChannelParams)?;
            Body::ChannelOpenReply {
                channel,
                status,
                params,
            }
        }
        ftype::CHANNEL_CLOSE => Body::ChannelClose {
            channel: r.u8()?,
            reason: r.u8()?,
        },
        ftype::RECORD_SINGLE => {
            let channel = r.u8()?;
            let record_id = r.u16()?;
            let record = r.rest().to_vec();
            if record.is_empty() {
                return discard("7.2", "empty record");
            }
            check_record_channel(channel)?; // ERROR only for an otherwise valid frame
            Body::RecordSingle {
                channel,
                record_id,
                record,
            }
        }
        ftype::RECORD_FRAGMENT => {
            let channel = r.u8()?;
            let record_id = r.u16()?;
            let index = r.u16()?;
            let count = r.u16()?;
            let fragment = r.rest().to_vec();
            if count < 2 || index >= count || fragment.is_empty() {
                return discard("7.2", "fragment count, index or bytes out of range");
            }
            check_record_channel(channel)?;
            Body::RecordFragment {
                channel,
                record_id,
                index,
                count,
                fragment,
            }
        }
        ftype::RECORD_ACK => {
            let credit = r.u16()?;
            let count = r.u8()?;
            if !(1..=16).contains(&count) {
                return discard("7.4", "entry count outside 1 to 16");
            }
            let mut entries = Vec::new();
            for _ in 0..count {
                let channel = r.u8()?;
                let record_id = r.u16()?;
                let status = match r.u8()? {
                    0 => {
                        let base = r.u16()?;
                        let len = r.u8()? as usize;
                        if !(1..=32).contains(&len) {
                            return discard("7.4", "bitmap length outside 1 to 32");
                        }
                        AckStatus::Partial {
                            base,
                            bitmap: r.take(len)?.to_vec(),
                        }
                    }
                    1 => AckStatus::Received,
                    2 => AckStatus::Accepted,
                    3 => AckStatus::Rejected(r.u8()?),
                    _ => return discard("7.4", "unassigned entry status"),
                };
                entries.push(AckEntry {
                    channel,
                    record_id,
                    status,
                });
            }
            r.end()?;
            Body::RecordAck { credit, entries }
        }
        ftype::RECORD_CANCEL => {
            let channel = r.u8()?;
            let record_id = r.u16()?;
            r.end()?;
            check_record_channel(channel)?;
            Body::RecordCancel { channel, record_id }
        }
        ftype::DATAGRAM => {
            let channel = r.u8()?;
            let payload = r.rest().to_vec();
            if payload.is_empty() {
                return discard("7.8", "empty datagram");
            }
            if channel == 0 || channel == 255 {
                return discard("7.1", "channels 0 and 255 carry no application data");
            }
            Body::Datagram { channel, payload }
        }
        ftype::QSY_PROPOSE..=ftype::QSY_COMMIT_ACK => {
            let transition_id = r.u16()?;
            if transition_id == 0 {
                return discard("12.2", "transition ID 0");
            }
            match t {
                ftype::QSY_PROPOSE => {
                    let eval_window = r.u16()?;
                    let count = r.u8()?;
                    if !(1..=3).contains(&count) {
                        return discard("12.2", "candidate count outside 1 to 3");
                    }
                    let candidates = (0..count)
                        .map(|_| {
                            Ok(Candidate {
                                dial_hz: r.u32()?,
                                channel_profile: r.u16()?,
                            })
                        })
                        .collect::<Result<Vec<_>, DecodeError>>()?;
                    Body::QsyPropose {
                        transition_id,
                        eval_window,
                        candidates,
                    }
                }
                ftype::QSY_ACCEPT => Body::QsyAccept {
                    transition_id,
                    index: r.u8()?,
                },
                ftype::QSY_REJECT => Body::QsyReject {
                    transition_id,
                    reason: r.u8()?,
                },
                ftype::QSY_COMMIT => Body::QsyCommit {
                    transition_id,
                    index: r.u8()?,
                    remaining_delay: r.u16()?,
                    confirmation_window: r.u16()?,
                    retries_remaining: r.u8()?,
                },
                _ => Body::QsyCommitAck {
                    transition_id,
                    index: r.u8()?,
                },
            }
        }
        _ => unreachable!("type checked in step 4"),
    };
    r.end()?;
    Ok(body)
}

// ------------------------------------------------------------------ writing

/// A frame that cannot be encoded as a valid frame.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EncodeError(pub String);

fn bad<T>(why: impl Into<String>) -> Result<T, EncodeError> {
    Err(EncodeError(why.into()))
}

/// Profile ID 0x0000 is reserved as invalid (spec 5.8): a station never sends
/// it, wherever a profile is named, though decoding still accepts it so the
/// session layer can refuse it (decisions 0009, 0081).
fn sendable_profile(id: u16) -> Result<(), EncodeError> {
    if id == 0 {
        return bad("profile ID 0x0000 is reserved as invalid (spec 5.8)");
    }
    Ok(())
}

/// Profile ID (2) and version (1).
fn put_profile(out: &mut Vec<u8>, p: &ProfileRef) -> Result<(), EncodeError> {
    sendable_profile(p.id)?;
    out.extend_from_slice(&p.id.to_be_bytes());
    out.push(p.version);
    Ok(())
}

/// A beacon's profile lists (TLVs 0x02 and 0x03, spec 5.7) name profiles too.
fn put_tlvs(out: &mut Vec<u8>, tlvs: &[Tlv], place: TlvPlace) -> Result<(), EncodeError> {
    for t in tlvs {
        let Ok(len) = u8::try_from(t.value.len()) else {
            return bad("TLV value longer than 255 bytes");
        };
        if place == TlvPlace::Beacon && matches!(t.kind & 0x7F, 0x02 | 0x03) {
            for entry in t.value.chunks(3) {
                if let [hi, lo, ..] = entry {
                    sendable_profile(u16::from_be_bytes([*hi, *lo]))?;
                }
            }
        }
        out.push(t.kind);
        out.push(len);
        out.extend_from_slice(&t.value);
    }
    Ok(())
}

fn put_callsign(out: &mut Vec<u8>, c: &str) -> Result<(), EncodeError> {
    if !callsign::is_valid(c.as_bytes()) {
        return bad(format!("invalid callsign {c:?}"));
    }
    out.push(c.len() as u8);
    out.extend_from_slice(c.as_bytes());
    Ok(())
}

/// Encodes a frame. The result decodes back to the same frame; anything the
/// decoder would refuse is refused here too.
pub fn encode(frame: &Frame, ctx: &Context) -> Result<Vec<u8>, EncodeError> {
    let mut out = vec![VERSION];
    match &frame.header {
        Header::Discovery {
            ftype,
            sequence,
            source,
            destination,
        } => {
            out.push(*ftype);
            out.push(0);
            out.extend_from_slice(&sequence.to_be_bytes());
            let dst = destination.as_deref().unwrap_or("");
            out.push(source.len() as u8);
            out.push(dst.len() as u8);
            out.extend_from_slice(source.as_bytes());
            out.extend_from_slice(dst.as_bytes());
        }
        Header::Session {
            ftype,
            session_id,
            sequence,
            dir_responder,
            poll,
            packed,
        } => {
            out.push(*ftype);
            out.push(u8::from(*dir_responder) | (u8::from(*poll) << 1) | (u8::from(*packed) << 2));
            out.extend_from_slice(&session_id.to_be_bytes());
            out.extend_from_slice(&sequence.to_be_bytes());
        }
    }
    encode_body(&mut out, &frame.body)?;
    let crc = crc32c(&out);
    out.extend_from_slice(&crc.to_be_bytes());
    // The decoder is the single source of validity: what it refuses is not a frame.
    match decode(&out, ctx) {
        Ok(back) if back == *frame => Ok(out),
        Ok(_) => bad("frame does not round-trip"),
        Err(e) => bad(format!("not a valid frame: {} ({})", e.detail, e.rule)),
    }
}

fn encode_body(out: &mut Vec<u8>, body: &Body) -> Result<(), EncodeError> {
    match body {
        Body::Beacon {
            status,
            capabilities,
            presence_ttl,
            channel_profile,
            tlvs,
        } => {
            out.push(*status);
            out.extend_from_slice(&capabilities.to_be_bytes());
            out.extend_from_slice(&presence_ttl.to_be_bytes());
            out.extend_from_slice(&channel_profile.to_be_bytes());
            put_tlvs(out, tlvs, TlvPlace::Beacon)?;
        }
        Body::SessionRequest {
            request_id,
            initiator_half,
            capabilities,
            max_record,
            credit,
            link_offers,
            channels,
            tlvs,
        } => {
            out.extend_from_slice(&request_id.to_be_bytes());
            out.extend_from_slice(&initiator_half.to_be_bytes());
            out.extend_from_slice(&capabilities.to_be_bytes());
            out.extend_from_slice(&max_record.to_be_bytes());
            out.extend_from_slice(&credit.to_be_bytes());
            out.push(link_offers.len() as u8);
            for p in link_offers {
                put_profile(out, p)?;
            }
            out.push(channels.len() as u8);
            for c in channels {
                put_profile(out, &c.app)?;
                let mut params = Vec::new();
                put_tlvs(&mut params, &c.params, TlvPlace::ChannelParams)?;
                out.push(params.len() as u8);
                out.extend_from_slice(&params);
            }
            put_tlvs(out, tlvs, TlvPlace::Session)?;
        }
        Body::SessionAccept {
            request_id,
            session_id,
            capabilities,
            max_record,
            credit,
            link,
            channels,
            tlvs,
        } => {
            out.extend_from_slice(&request_id.to_be_bytes());
            out.extend_from_slice(&session_id.to_be_bytes());
            out.extend_from_slice(&capabilities.to_be_bytes());
            out.extend_from_slice(&max_record.to_be_bytes());
            out.extend_from_slice(&credit.to_be_bytes());
            put_profile(out, link)?;
            out.push(channels.len() as u8);
            for c in channels {
                out.push(c.status);
                let mut params = Vec::new();
                put_tlvs(&mut params, &c.params, TlvPlace::ChannelParams)?;
                out.push(params.len() as u8);
                out.extend_from_slice(&params);
            }
            put_tlvs(out, tlvs, TlvPlace::Session)?;
        }
        Body::SessionReject {
            request_id,
            reason,
            retry_after,
        } => {
            out.extend_from_slice(&request_id.to_be_bytes());
            out.push(*reason);
            out.extend_from_slice(&retry_after.to_be_bytes());
        }
        Body::Resume {
            session_id,
            cause,
            transition_id,
        } => {
            out.extend_from_slice(&session_id.to_be_bytes());
            out.push(*cause);
            out.extend_from_slice(&transition_id.to_be_bytes());
        }
        Body::ResumeAck {
            session_id,
            status,
            credit,
        } => {
            out.extend_from_slice(&session_id.to_be_bytes());
            out.push(*status);
            out.extend_from_slice(&credit.to_be_bytes());
        }
        Body::LinkProbe {
            probe_id,
            transition_id,
            utc,
        } => {
            out.extend_from_slice(&probe_id.to_be_bytes());
            out.extend_from_slice(&transition_id.to_be_bytes());
            out.extend_from_slice(&utc.to_be_bytes());
        }
        Body::LinkProbeReply {
            probe_id,
            transition_id,
            utc,
            snr_db,
            credit,
        } => {
            out.extend_from_slice(&probe_id.to_be_bytes());
            out.extend_from_slice(&transition_id.to_be_bytes());
            out.extend_from_slice(&utc.to_be_bytes());
            match snr_db {
                Some(-128) => return bad("SNR -128 dB collides with 'unknown'"),
                Some(v) => out.push(*v as u8),
                None => out.push(0x80),
            }
            out.extend_from_slice(&credit.to_be_bytes());
        }
        Body::CallsignId { callsign } => put_callsign(out, callsign)?,
        Body::Disconnect { reason, callsign } => {
            out.push(*reason);
            put_callsign(out, callsign)?;
        }
        Body::DisconnectAck { reason } => out.push(*reason),
        Body::Error {
            code,
            ref_type,
            ref_sequence,
        } => {
            out.extend_from_slice(&code.to_be_bytes());
            out.push(*ref_type);
            out.extend_from_slice(&ref_sequence.to_be_bytes());
        }
        Body::ChannelOpen {
            channel,
            app,
            params,
        } => {
            out.push(*channel);
            put_profile(out, app)?;
            put_tlvs(out, params, TlvPlace::ChannelParams)?;
        }
        Body::ChannelOpenReply {
            channel,
            status,
            params,
        } => {
            out.push(*channel);
            out.push(*status);
            put_tlvs(out, params, TlvPlace::ChannelParams)?;
        }
        Body::ChannelClose { channel, reason } => {
            out.push(*channel);
            out.push(*reason);
        }
        Body::RecordSingle {
            channel,
            record_id,
            record,
        } => {
            out.push(*channel);
            out.extend_from_slice(&record_id.to_be_bytes());
            out.extend_from_slice(record);
        }
        Body::RecordFragment {
            channel,
            record_id,
            index,
            count,
            fragment,
        } => {
            out.push(*channel);
            out.extend_from_slice(&record_id.to_be_bytes());
            out.extend_from_slice(&index.to_be_bytes());
            out.extend_from_slice(&count.to_be_bytes());
            out.extend_from_slice(fragment);
        }
        Body::RecordAck { credit, entries } => {
            out.extend_from_slice(&credit.to_be_bytes());
            out.push(entries.len() as u8);
            for e in entries {
                out.push(e.channel);
                out.extend_from_slice(&e.record_id.to_be_bytes());
                match &e.status {
                    AckStatus::Partial { base, bitmap } => {
                        out.push(0);
                        out.extend_from_slice(&base.to_be_bytes());
                        out.push(bitmap.len() as u8);
                        out.extend_from_slice(bitmap);
                    }
                    AckStatus::Received => out.push(1),
                    AckStatus::Accepted => out.push(2),
                    AckStatus::Rejected(reason) => out.extend_from_slice(&[3, *reason]),
                }
            }
        }
        Body::RecordCancel { channel, record_id } => {
            out.push(*channel);
            out.extend_from_slice(&record_id.to_be_bytes());
        }
        Body::Datagram { channel, payload } => {
            out.push(*channel);
            out.extend_from_slice(payload);
        }
        Body::QsyPropose {
            transition_id,
            eval_window,
            candidates,
        } => {
            out.extend_from_slice(&transition_id.to_be_bytes());
            out.extend_from_slice(&eval_window.to_be_bytes());
            out.push(candidates.len() as u8);
            for c in candidates {
                out.extend_from_slice(&c.dial_hz.to_be_bytes());
                out.extend_from_slice(&c.channel_profile.to_be_bytes());
            }
        }
        Body::QsyAccept {
            transition_id,
            index,
        }
        | Body::QsyCommitAck {
            transition_id,
            index,
        } => {
            out.extend_from_slice(&transition_id.to_be_bytes());
            out.push(*index);
        }
        Body::QsyReject {
            transition_id,
            reason,
        } => {
            out.extend_from_slice(&transition_id.to_be_bytes());
            out.push(*reason);
        }
        Body::QsyCommit {
            transition_id,
            index,
            remaining_delay,
            confirmation_window,
            retries_remaining,
        } => {
            out.extend_from_slice(&transition_id.to_be_bytes());
            out.push(*index);
            out.extend_from_slice(&remaining_delay.to_be_bytes());
            out.extend_from_slice(&confirmation_window.to_be_bytes());
            out.push(*retries_remaining);
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    const CTX: Context = Context {
        mtu: 256,
        discovery_max: 128,
    };

    fn session(t: u8, payload: &[u8]) -> Vec<u8> {
        let mut out = vec![VERSION, t, 0, 0x3A, 0x7C, 0x51, 0xE2, 0, 1];
        out.extend_from_slice(payload);
        let crc = crc32c(&out);
        out.extend_from_slice(&crc.to_be_bytes());
        out
    }

    #[test]
    fn error_0x0003_only_for_an_otherwise_valid_record_frame() {
        // Decision 0047: channel 0, valid otherwise: ERROR; channel 0 and empty: discard.
        let ok = decode(&session(ftype::RECORD_SINGLE, &[0, 0, 1, b'x']), &CTX).unwrap_err();
        assert_eq!(ok.action, Action::Error(0x0003));
        let empty = decode(&session(ftype::RECORD_SINGLE, &[0, 0, 1]), &CTX).unwrap_err();
        assert_eq!(empty.action, Action::Discard);
        let long = decode(&session(ftype::RECORD_CANCEL, &[255, 0, 1, 9]), &CTX).unwrap_err();
        assert_eq!(long.action, Action::Discard);
    }

    #[test]
    fn datagrams_on_reserved_channels_are_discarded() {
        for ch in [0u8, 255] {
            let e = decode(&session(ftype::DATAGRAM, &[ch, b'x']), &CTX).unwrap_err();
            assert_eq!((e.action, e.rule), (Action::Discard, "7.1"));
        }
        assert!(decode(&session(ftype::DATAGRAM, &[1, b'x']), &CTX).is_ok());
    }

    #[test]
    fn a_refused_channel_carries_no_parameters() {
        let reply = decode(
            &session(ftype::CHANNEL_OPEN_REPLY, &[2, 3, 0x10, 2, 4, 0]),
            &CTX,
        );
        assert_eq!(reply.unwrap_err().rule, "7.1");
        assert!(decode(&session(ftype::CHANNEL_OPEN_REPLY, &[2, 3]), &CTX).is_ok());
        assert!(decode(
            &session(ftype::CHANNEL_OPEN_REPLY, &[2, 0, 0x10, 2, 4, 0]),
            &CTX
        )
        .is_ok());
    }

    #[test]
    fn locators() {
        for ok in ["KM18", "KM18LA", "KM18LA42", "KM18LA42BX", "AA00", "RR99XX"] {
            assert!(valid_locator(ok.as_bytes()), "{ok}");
        }
        for bad in ["KZ18", "KM1", "KM18L", "KM18YA", "KM18LAA2", "km18"] {
            assert!(!valid_locator(bad.as_bytes()), "{bad}");
        }
    }

    #[test]
    fn encoding_refuses_what_decoding_refuses() {
        let header = Header::Session {
            ftype: ftype::LINK_PROBE,
            session_id: 1,
            sequence: 0,
            dir_responder: false,
            poll: true,
            packed: false,
        };
        let probe = Frame {
            header: header.clone(),
            body: Body::LinkProbe {
                probe_id: 1,
                transition_id: 0,
                utc: 0,
            },
        };
        assert!(encode(&probe, &CTX).is_ok());
        let mismatched = Frame {
            header,
            body: Body::DisconnectAck { reason: 0 },
        };
        assert!(encode(&mismatched, &CTX).is_err());
        let snr = Frame {
            header: Header::Session {
                ftype: ftype::LINK_PROBE_REPLY,
                session_id: 1,
                sequence: 0,
                dir_responder: true,
                poll: false,
                packed: false,
            },
            body: Body::LinkProbeReply {
                probe_id: 1,
                transition_id: 0,
                utc: 0,
                snr_db: Some(-128),
                credit: 0,
            },
        };
        assert!(encode(&snr, &CTX).is_err());
    }
}
