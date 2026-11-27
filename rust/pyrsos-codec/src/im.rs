// SPDX-License-Identifier: AGPL-3.0-or-later
//! Pyrsos-IM records, spec 10.2 and 10.3 step 1.

/// A MESSAGE record (IM type 0x01).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Message {
    pub uid: u64,
    pub created: u32,
    pub text: String,
}

pub const MAX_TEXT_DEFAULT: usize = 4096;

/// Parses a complete record. `Err(reason)` carries the reject reason of 10.3:
/// 0x10 invalid UTF-8, 0x11 unknown IM type, 0x12 text too long, 0x13 empty.
pub fn parse(record: &[u8], max_text: usize) -> Result<Message, u8> {
    match record.first() {
        Some(0x01) => {}
        _ => return Err(0x11),
    }
    let body = &record[1..];
    if body.len() < 12 {
        return Err(0x11); // not a MESSAGE of this version: shorter than its fixed fields
    }
    let uid = u64::from_be_bytes(body[0..8].try_into().unwrap());
    let created = u32::from_be_bytes(body[8..12].try_into().unwrap());
    let text = &body[12..];
    if text.is_empty() {
        return Err(0x13);
    }
    if text.len() > max_text {
        return Err(0x12);
    }
    // Strict UTF-8: Rust rejects overlong forms and surrogates.
    let text = std::str::from_utf8(text).map_err(|_| 0x10u8)?;
    Ok(Message {
        uid,
        created,
        text: text.to_owned(),
    })
}

pub fn encode(m: &Message) -> Vec<u8> {
    let mut out = vec![0x01];
    out.extend_from_slice(&m.uid.to_be_bytes());
    out.extend_from_slice(&m.created.to_be_bytes());
    out.extend_from_slice(m.text.as_bytes());
    out
}
