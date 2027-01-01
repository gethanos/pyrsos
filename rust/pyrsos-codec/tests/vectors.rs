// SPDX-License-Identifier: AGPL-3.0-or-later
//! Every golden vector of vectors/pyrsos-v1-vectors.json (spec 14): valid frames
//! decode to their fields and the fields encode to the exact bytes; invalid
//! frames get the stated outcome under the cited rule; Pyrsos-IM records,
//! anti-replay sequences and callsign ordering as listed.
//!
//! Expected frames are built here from the JSON fields, never by the decoder
//! under test.

use std::cmp::Ordering;

use pyrsos_codec::frame::{
    AckEntry, AckStatus, Candidate, ChannelRequest, ChannelResult, ProfileRef, Tlv,
};
use pyrsos_codec::window::{Verdict, Window};
use pyrsos_codec::{callsign, decode, encode, im, Action, Body, Context, Frame, Header};
use serde_json::Value;

// Pyrsos-SIM (spec Appendix A.1): session MTU 256, discovery maximum 128.
const CTX: Context = Context {
    mtu: 256,
    discovery_max: 128,
};

fn vectors() -> Value {
    let path = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../vectors/pyrsos-v1-vectors.json"
    );
    serde_json::from_str(&std::fs::read_to_string(path).expect("vector file")).expect("JSON")
}

fn hex(s: &str) -> Vec<u8> {
    (0..s.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&s[i..i + 2], 16).unwrap())
        .collect()
}

fn num(v: &Value) -> u64 {
    match v {
        Value::Number(n) => n.as_u64().unwrap(),
        Value::String(s) => u64::from_str_radix(s.trim_start_matches("0x"), 16).unwrap(),
        _ => panic!("not a number: {v}"),
    }
}

fn u8f(f: &Value, k: &str) -> u8 {
    num(&f[k]) as u8
}
fn u16f(f: &Value, k: &str) -> u16 {
    num(&f[k]) as u16
}
fn u32f(f: &Value, k: &str) -> u32 {
    num(&f[k]) as u32
}

fn profile(v: &Value) -> ProfileRef {
    ProfileRef {
        id: num(&v[0]) as u16,
        version: num(&v[1]) as u8,
    }
}

fn profiles_value(list: &Value) -> Vec<u8> {
    let mut out = Vec::new();
    for p in list.as_array().unwrap() {
        let p = profile(p);
        out.extend_from_slice(&p.id.to_be_bytes());
        out.push(p.version);
    }
    out
}

fn tlvs(list: &Value) -> Vec<Tlv> {
    list.as_array()
        .unwrap()
        .iter()
        .map(|t| {
            let kind = num(&t["type"]) as u8;
            let value = if let Some(v) = t.get("value_hex") {
                hex(v.as_str().unwrap())
            } else if let Some(l) = t.get("link_profiles") {
                profiles_value(l)
            } else if let Some(a) = t.get("app_profiles") {
                profiles_value(a)
            } else if let Some(loc) = t.get("locator") {
                loc.as_str().unwrap().as_bytes().to_vec()
            } else if let Some(m) = t.get("max_text") {
                (num(m) as u16).to_be_bytes().to_vec()
            } else {
                panic!("TLV not understood by the test: {t}")
            };
            Tlv { kind, value }
        })
        .collect()
}

fn bitmap(base: u16, held: &Value) -> Vec<u8> {
    let held: Vec<u16> = held
        .as_array()
        .unwrap()
        .iter()
        .map(|h| num(h) as u16)
        .collect();
    let top = held.iter().map(|h| h - base).max().unwrap_or(0) as usize;
    let mut bits = vec![0u8; top / 8 + 1];
    for h in held {
        let k = (h - base) as usize;
        bits[k / 8] |= 1 << (k % 8);
    }
    bits
}

fn type_code(name: &str) -> u8 {
    use pyrsos_codec::frame::ftype::*;
    match name {
        "BEACON" => BEACON,
        "SESSION_REQUEST" => SESSION_REQUEST,
        "SESSION_ACCEPT" => SESSION_ACCEPT,
        "SESSION_REJECT" => SESSION_REJECT,
        "RESUME" => RESUME,
        "RESUME_ACK" => RESUME_ACK,
        "LINK_PROBE" => LINK_PROBE,
        "LINK_PROBE_REPLY" => LINK_PROBE_REPLY,
        "CALLSIGN_ID" => CALLSIGN_ID,
        "DISCONNECT" => DISCONNECT,
        "DISCONNECT_ACK" => DISCONNECT_ACK,
        "ERROR" => ERROR,
        "CHANNEL_OPEN" => CHANNEL_OPEN,
        "CHANNEL_OPEN_REPLY" => CHANNEL_OPEN_REPLY,
        "CHANNEL_CLOSE" => CHANNEL_CLOSE,
        "RECORD_SINGLE" => RECORD_SINGLE,
        "RECORD_FRAGMENT" => RECORD_FRAGMENT,
        "RECORD_ACK" => RECORD_ACK,
        "RECORD_CANCEL" => RECORD_CANCEL,
        "DATAGRAM" => DATAGRAM,
        "QSY_PROPOSE" => QSY_PROPOSE,
        "QSY_ACCEPT" => QSY_ACCEPT,
        "QSY_REJECT" => QSY_REJECT,
        "QSY_COMMIT" => QSY_COMMIT,
        "QSY_COMMIT_ACK" => QSY_COMMIT_ACK,
        _ => panic!("unknown type {name}"),
    }
}

/// The frame a valid vector describes, from its JSON fields alone.
fn expected(v: &Value) -> Frame {
    let f = &v["fields"];
    let name = f["type"].as_str().unwrap();
    let t = type_code(name);
    let header = if v["envelope"] == "discovery" {
        Header::Discovery {
            ftype: t,
            sequence: u16f(f, "sequence"),
            source: v["source"].as_str().unwrap().to_owned(),
            destination: v["destination"].as_str().map(str::to_owned),
        }
    } else {
        Header::Session {
            ftype: t,
            session_id: num(&Value::String(v["session_id"].as_str().unwrap().into())) as u32,
            sequence: u16f(f, "sequence"),
            dir_responder: num(&f["flags"]["dir"]) == 1,
            poll: num(&f["flags"]["poll"]) == 1,
            packed: f["flags"].get("packed").is_some_and(|p| num(p) == 1),
        }
    };
    let body = match name {
        "BEACON" => Body::Beacon {
            status: u8f(f, "status"),
            capabilities: u16f(f, "capabilities"),
            presence_ttl: u16f(f, "presence_ttl"),
            channel_profile: u16f(f, "channel_profile"),
            tlvs: tlvs(&f["tlvs"]),
        },
        "SESSION_REQUEST" => Body::SessionRequest {
            request_id: u16f(f, "request_id"),
            initiator_half: u16f(f, "initiator_half"),
            capabilities: u16f(f, "capabilities"),
            max_record: u32f(f, "max_record"),
            credit: u16f(f, "credit"),
            link_offers: f["link_offers"]
                .as_array()
                .unwrap()
                .iter()
                .map(profile)
                .collect(),
            channels: f["channels"]
                .as_array()
                .unwrap()
                .iter()
                .map(|c| ChannelRequest {
                    app: ProfileRef {
                        id: u16f(c, "app"),
                        version: u8f(c, "version"),
                    },
                    params: tlvs(&c["params"]),
                })
                .collect(),
            tlvs: tlvs(&f["tlvs"]),
        },
        "SESSION_ACCEPT" => Body::SessionAccept {
            request_id: u16f(f, "request_id"),
            session_id: u32f(f, "session_id"),
            capabilities: u16f(f, "capabilities"),
            max_record: u32f(f, "max_record"),
            credit: u16f(f, "credit"),
            link: profile(&f["link"]),
            channels: f["channels"]
                .as_array()
                .unwrap()
                .iter()
                .map(|c| ChannelResult {
                    status: u8f(c, "status"),
                    params: tlvs(&c["params"]),
                })
                .collect(),
            tlvs: tlvs(&f["tlvs"]),
        },
        "SESSION_REJECT" => Body::SessionReject {
            request_id: u16f(f, "request_id"),
            reason: u8f(f, "reason"),
            retry_after: u16f(f, "retry_after"),
        },
        "RESUME" => Body::Resume {
            session_id: u32f(f, "session_id"),
            cause: u8f(f, "cause"),
            transition_id: u16f(f, "transition_id"),
        },
        "RESUME_ACK" => Body::ResumeAck {
            session_id: u32f(f, "session_id"),
            status: u8f(f, "status"),
            credit: u16f(f, "credit"),
        },
        "LINK_PROBE" => Body::LinkProbe {
            probe_id: u16f(f, "probe_id"),
            transition_id: u16f(f, "transition_id"),
            utc: u32f(f, "utc"),
        },
        "LINK_PROBE_REPLY" => Body::LinkProbeReply {
            probe_id: u16f(f, "probe_id"),
            transition_id: u16f(f, "transition_id"),
            utc: u32f(f, "utc"),
            snr_db: f["snr_db"].as_i64().map(|s| s as i8),
            credit: u16f(f, "credit"),
        },
        "CALLSIGN_ID" => Body::CallsignId {
            callsign: f["callsign"].as_str().unwrap().into(),
        },
        "DISCONNECT" => Body::Disconnect {
            reason: u8f(f, "reason"),
            callsign: f["callsign"].as_str().unwrap().into(),
        },
        "DISCONNECT_ACK" => Body::DisconnectAck {
            reason: u8f(f, "reason"),
        },
        "ERROR" => Body::Error {
            code: u16f(f, "code"),
            ref_type: u8f(f, "ref_type"),
            ref_sequence: u16f(f, "ref_sequence"),
        },
        "CHANNEL_OPEN" => Body::ChannelOpen {
            channel: u8f(f, "channel"),
            app: ProfileRef {
                id: u16f(f, "app"),
                version: u8f(f, "version"),
            },
            params: tlvs(&f["params"]),
        },
        "CHANNEL_OPEN_REPLY" => Body::ChannelOpenReply {
            channel: u8f(f, "channel"),
            status: u8f(f, "status"),
            params: tlvs(&f["params"]),
        },
        "CHANNEL_CLOSE" => Body::ChannelClose {
            channel: u8f(f, "channel"),
            reason: u8f(f, "reason"),
        },
        "RECORD_SINGLE" => Body::RecordSingle {
            channel: u8f(f, "channel"),
            record_id: u16f(f, "record_id"),
            record: hex(f["record_hex"].as_str().unwrap()),
        },
        "RECORD_FRAGMENT" => Body::RecordFragment {
            channel: u8f(f, "channel"),
            record_id: u16f(f, "record_id"),
            index: u16f(f, "index"),
            count: u16f(f, "count"),
            fragment: hex(f["fragment_hex"].as_str().unwrap()),
        },
        "RECORD_ACK" => Body::RecordAck {
            credit: u16f(f, "credit"),
            entries: f["entries"]
                .as_array()
                .unwrap()
                .iter()
                .map(|e| AckEntry {
                    channel: u8f(e, "channel"),
                    record_id: u16f(e, "record_id"),
                    status: match e["status"].as_str().unwrap() {
                        "PARTIAL" => AckStatus::Partial {
                            base: u16f(e, "base"),
                            bitmap: bitmap(u16f(e, "base"), &e["held"]),
                        },
                        "RECEIVED" => AckStatus::Received,
                        "ACCEPTED" => AckStatus::Accepted,
                        "REJECTED" => AckStatus::Rejected(u8f(e, "reason")),
                        s => panic!("status {s}"),
                    },
                })
                .collect(),
        },
        "RECORD_CANCEL" => Body::RecordCancel {
            channel: u8f(f, "channel"),
            record_id: u16f(f, "record_id"),
        },
        "DATAGRAM" => Body::Datagram {
            channel: u8f(f, "channel"),
            payload: hex(f["payload_hex"].as_str().unwrap()),
        },
        "QSY_PROPOSE" => Body::QsyPropose {
            transition_id: u16f(f, "transition_id"),
            eval_window: u16f(f, "eval_window_100ms"),
            candidates: f["candidates"]
                .as_array()
                .unwrap()
                .iter()
                .map(|c| Candidate {
                    dial_hz: u32f(c, "dial_hz"),
                    channel_profile: u16f(c, "channel_profile"),
                })
                .collect(),
        },
        "QSY_ACCEPT" => Body::QsyAccept {
            transition_id: u16f(f, "transition_id"),
            index: u8f(f, "index"),
        },
        "QSY_REJECT" => Body::QsyReject {
            transition_id: u16f(f, "transition_id"),
            reason: u8f(f, "reason"),
        },
        "QSY_COMMIT" => Body::QsyCommit {
            transition_id: u16f(f, "transition_id"),
            index: u8f(f, "index"),
            remaining_delay: u16f(f, "remaining_delay_100ms"),
            confirmation_window: u16f(f, "confirmation_window_100ms"),
            retries_remaining: u8f(f, "retries_remaining"),
        },
        "QSY_COMMIT_ACK" => Body::QsyCommitAck {
            transition_id: u16f(f, "transition_id"),
            index: u8f(f, "index"),
        },
        _ => unreachable!(),
    };
    Frame { header, body }
}

#[test]
fn every_valid_frame_decodes_to_its_fields_and_encodes_to_its_bytes() {
    let v = vectors();
    let mut problems = Vec::new();
    for vec in v["frames_valid"].as_array().unwrap() {
        let id = vec["id"].as_str().unwrap();
        let data = hex(vec["frame_hex"].as_str().unwrap());
        let want = expected(vec);
        match decode(&data, &CTX) {
            Ok(got) if got == want => {}
            Ok(got) => problems.push(format!("{id}: decoded {got:?}, fields say {want:?}")),
            Err(e) => problems.push(format!("{id}: decode failed: {e:?}")),
        }
        match encode(&want, &CTX) {
            Ok(bytes) if bytes == data => {}
            Ok(bytes) => problems.push(format!("{id}: encoded {bytes:02X?}")),
            Err(e) => problems.push(format!("{id}: encode failed: {e:?}")),
        }
    }
    assert_eq!(v["frames_valid"].as_array().unwrap().len(), 31);
    assert!(problems.is_empty(), "{}", problems.join("\n"));
}

/// The vector's `spec_rule`, as rule strings: "5.3, 5.4 step 5" gives both.
fn rule_agrees(rule: &str, spec_rule: &str) -> bool {
    let cited: Vec<&str> = spec_rule.split(',').map(str::trim).collect();
    // Steps of 5.4 that enforce a rule stated elsewhere: step 4 the type range of
    // 5.5, step 5 the reserved flags of 5.3.
    let enforced = match rule {
        "5.4 step 4" => Some("5.5"),
        "5.4 step 5" => Some("5.3"),
        _ => None,
    };
    cited.contains(&rule) || enforced.is_some_and(|e| cited.contains(&e))
}

#[test]
fn every_invalid_frame_gets_the_stated_outcome_under_the_cited_rule() {
    let v = vectors();
    let mut problems = Vec::new();
    for vec in v["frames_invalid"].as_array().unwrap() {
        let id = vec["id"].as_str().unwrap();
        let data = hex(vec["frame_hex"].as_str().unwrap());
        let expected = vec["expected"].as_str().unwrap();
        let rule = vec["spec_rule"].as_str().unwrap();
        let got = decode(&data, &CTX);
        match (expected, got) {
            ("initiator fails setup", Ok(frame)) => {
                // Decodes; the initiator's checks of spec 6.4 refuse it.
                match &frame.body {
                    Body::SessionAccept { session_id, .. } if session_id & 0xFFFF == 0 => {}
                    other => problems.push(format!("{id}: decoded {other:?}")),
                }
                if encode(&frame, &CTX).as_deref() != Ok(&data[..]) {
                    problems.push(format!("{id}: does not re-encode byte for byte"));
                }
            }
            ("discard" | "discard silently", Err(e)) if e.action == Action::Discard => {
                if !rule_agrees(e.rule, rule) {
                    problems.push(format!(
                        "{id}: rejected under {}, vector cites {rule}",
                        e.rule
                    ));
                }
            }
            ("discard; ERROR 0x0003", Err(e)) if e.action == Action::Error(0x0003) => {
                if !rule_agrees(e.rule, rule) {
                    problems.push(format!(
                        "{id}: rejected under {}, vector cites {rule}",
                        e.rule
                    ));
                }
            }
            (_, got) => problems.push(format!("{id}: got {got:?}, expected {expected:?}")),
        }
    }
    assert_eq!(v["frames_invalid"].as_array().unwrap().len(), 35);
    assert!(problems.is_empty(), "{}", problems.join("\n"));
}

#[test]
fn crc_check_value() {
    let v = vectors();
    let check = &v["crc32c_check"];
    let crc = pyrsos_codec::crc32c::crc32c(check["input_ascii"].as_str().unwrap().as_bytes());
    assert_eq!(
        crc,
        num(&Value::String(check["crc"].as_str().unwrap().into())) as u32
    );
}

#[test]
fn pyrsos_im_records() {
    let v = vectors();
    for r in v["im_records_valid"].as_array().unwrap() {
        let bytes = hex(r["record_hex"].as_str().unwrap());
        let f = &r["fields"];
        let want = im::Message {
            uid: num(&f["uid"]),
            created: num(&f["created"]) as u32,
            text: f["text"].as_str().unwrap().into(),
        };
        assert_eq!(
            im::parse(&bytes, im::MAX_TEXT_DEFAULT),
            Ok(want.clone()),
            "{}",
            r["id"]
        );
        assert_eq!(im::encode(&want), bytes);
    }
    for r in v["im_records_invalid"].as_array().unwrap() {
        let bytes = hex(r["record_hex"].as_str().unwrap());
        let reason = num(&r["expected_reject"]) as u8;
        assert_eq!(
            im::parse(&bytes, im::MAX_TEXT_DEFAULT),
            Err(reason),
            "{}",
            r["id"]
        );
    }
}

#[test]
fn anti_replay_sequences() {
    let v = vectors();
    for case in v["anti_replay"].as_array().unwrap() {
        let mut w = Window::new(num(&case["window"]) as u16);
        for (seq, want) in case["sequences"]
            .as_array()
            .unwrap()
            .iter()
            .zip(case["expected"].as_array().unwrap())
        {
            let got = match w.check(num(seq) as u16) {
                Verdict::Accept => "accept",
                Verdict::Duplicate => "duplicate",
                Verdict::Stale => "stale",
            };
            assert_eq!(got, want.as_str().unwrap(), "{} at {}", case["id"], seq);
        }
    }
}

#[test]
fn callsign_ordering() {
    let v = vectors();
    for case in v["callsign_order"].as_array().unwrap() {
        let (a, b) = (case["a"].as_str().unwrap(), case["b"].as_str().unwrap());
        let lower = case["lower"].as_str().unwrap();
        let got = if callsign::compare(a, b) == Ordering::Less {
            a
        } else {
            b
        };
        assert_eq!(got, lower);
    }
}

#[test]
fn profile_0_is_never_encoded_but_still_decoded() {
    // Spec 5.8 reserves profile ID 0x0000 as invalid (decision 0081): a station
    // cannot encode it; a received one still decodes, so the session layer can
    // refuse it (decision 0009).
    let v = vectors();
    let mut checked = false;
    for vec in v["frames_valid"].as_array().unwrap() {
        let data = hex(vec["frame_hex"].as_str().unwrap());
        let mut frame = decode(&data, &CTX).unwrap();
        let Body::SessionAccept { link, .. } = &mut frame.body else {
            continue;
        };
        let id = link.id.to_be_bytes();
        link.id = 0;
        assert!(encode(&frame, &CTX).is_err(), "profile 0 was encoded");
        let at = data.windows(2).position(|w| w == id).unwrap();
        let mut zeroed = data.clone();
        zeroed[at] = 0;
        zeroed[at + 1] = 0;
        let crc_at = zeroed.len() - 4; // the frame's CRC covers the change
        let crc = pyrsos_codec::crc32c::crc32c(&zeroed[..crc_at]);
        zeroed[crc_at..].copy_from_slice(&crc.to_be_bytes());
        if let Ok(decoded) = decode(&zeroed, &CTX) {
            if let Body::SessionAccept { link, .. } = decoded.body {
                assert_eq!(link.id, 0);
                checked = true;
            }
        }
    }
    assert!(checked, "no SESSION_ACCEPT vector decoded with profile 0");
}

#[test]
fn profile_0_in_a_beacon_profile_list_is_never_encoded() {
    // A beacon names profiles in its TLVs 0x02 and 0x03 (spec 5.7), and the same
    // rule holds there. This beacon offers application profile 0x0000: it still
    // decodes, and encoding it is refused, as in the Python codec.
    let data =
        hex("010100000106005356315445550000020E1000010203800101030300000101044B4D31384BD957AB");
    let frame = decode(&data, &CTX).unwrap();
    assert!(matches!(frame.body, Body::Beacon { .. }));
    assert!(encode(&frame, &CTX).is_err(), "profile 0 was encoded");
}
