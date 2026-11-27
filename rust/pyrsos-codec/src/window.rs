// SPDX-License-Identifier: AGPL-3.0-or-later
//! The anti-replay window, spec 4.4 receive algorithm.

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Verdict {
    Accept,
    Duplicate,
    Stale,
}

/// One direction's window of `size` sequence numbers (32 to 1024).
#[derive(Debug, Clone)]
pub struct Window {
    size: u16,
    highest: Option<u16>,
    seen: Vec<bool>, // seen[k]: highest - k was accepted, k < size
}

impl Window {
    pub fn new(size: u16) -> Self {
        assert!((32..=1024).contains(&size), "window size 32 to 1024");
        Window {
            size,
            highest: None,
            seen: vec![false; size as usize],
        }
    }

    pub fn check(&mut self, seq: u16) -> Verdict {
        let Some(highest) = self.highest else {
            self.highest = Some(seq); // rule 1
            self.seen[0] = true;
            return Verdict::Accept;
        };
        let d = seq.wrapping_sub(highest) as u32; // rule 2
        let w = self.size as u32;
        if d > 0 && d < 32768 {
            // rule 3: newer; shift by d
            let shift = d.min(w) as usize;
            self.seen.rotate_right(shift);
            for bit in self.seen.iter_mut().take(shift) {
                *bit = false;
            }
            self.seen[0] = true;
            self.highest = Some(seq);
            return Verdict::Accept;
        }
        let back = 65536 - d; // how far behind highest, when d != 0
        if d == 0 || (back < w && self.seen[back as usize]) {
            return Verdict::Duplicate; // rule 4
        }
        if back < w {
            self.seen[back as usize] = true; // rule 5
            return Verdict::Accept;
        }
        Verdict::Stale // rule 6
    }
}
