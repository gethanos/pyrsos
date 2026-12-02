// SPDX-License-Identifier: AGPL-3.0-or-later
//! Reads frames as hex, one per line, and prints the verdict of each: "OK" and
//! the frame encoded again, or "ERR", the action and the rule. Used to compare
//! this codec with another one on the same inputs.

use std::io::{self, BufRead, Write};

use pyrsos_codec::{decode, encode, Action, Context};

fn main() {
    let args: Vec<usize> = std::env::args()
        .skip(1)
        .map(|a| a.parse().unwrap())
        .collect();
    let ctx = Context {
        mtu: *args.first().unwrap_or(&256),
        discovery_max: *args.get(1).unwrap_or(&128),
    };
    let stdout = io::stdout();
    let mut out = stdout.lock();
    for line in io::stdin().lock().lines() {
        let line = line.unwrap();
        let data: Vec<u8> = (0..line.len() / 2)
            .map(|i| u8::from_str_radix(&line[2 * i..2 * i + 2], 16).unwrap())
            .collect();
        match decode(&data, &ctx) {
            Ok(frame) => {
                let again = encode(&frame, &ctx)
                    .map(|b| b.iter().map(|x| format!("{x:02X}")).collect::<String>());
                writeln!(
                    out,
                    "OK {}",
                    // Decodes, but a station must never send it, such as profile
                    // 0x0000 (spec 5.8, decision 0081); the reason follows.
                    again.unwrap_or_else(|e| format!("not-sendable {}", e.0))
                )
                .unwrap();
            }
            Err(e) => {
                let action = match e.action {
                    Action::Discard => "discard".to_string(),
                    Action::Error(code) => format!("error:{code:#06x}"),
                };
                writeln!(out, "ERR {action} {}", e.rule).unwrap();
            }
        }
    }
}
