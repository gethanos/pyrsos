// SPDX-License-Identifier: AGPL-3.0-or-later
//! Callsigns on the wire, spec 4.1.

use std::cmp::Ordering;

/// Whether `s` is a canonical wire callsign: 1 to 12 characters from A-Z, 0-9
/// and '/', not starting or ending with '/', without "//".
pub fn is_valid(s: &[u8]) -> bool {
    !s.is_empty()
        && s.len() <= 12
        && s.iter()
            .all(|&c| c.is_ascii_uppercase() || c.is_ascii_digit() || c == b'/')
        && s[0] != b'/'
        && s[s.len() - 1] != b'/'
        && !s.windows(2).any(|w| w == b"//")
}

/// Spec 4.1 ordering: canonical ASCII bytes left to right; a prefix is lower.
/// This is exactly lexicographic byte order.
pub fn compare(a: &str, b: &str) -> Ordering {
    a.as_bytes().cmp(b.as_bytes())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validity() {
        for ok in ["SV1TEU", "SV1TEU/P", "DL/SV1TEU", "A", "ABCDEFGHIJKL"] {
            assert!(is_valid(ok.as_bytes()), "{ok}");
        }
        for bad in [
            "",
            "sv1teu",
            "ABCDEFGHIJKLM",
            "/SV1",
            "SV1/",
            "SV1//P",
            "SV-1",
        ] {
            assert!(!is_valid(bad.as_bytes()), "{bad}");
        }
    }
}
