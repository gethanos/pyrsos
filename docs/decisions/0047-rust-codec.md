<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0047 The second codec, in Rust

- Task: T0.4 (gate M0)
- Status: accepted
- Wire impact: none; the wire format becomes a public interoperability freeze

## Decisions

1. **Written from the specification.** `rust/pyrsos-codec` implements spec 4.1 (callsigns and
   their order), 4.3 (CRC-32C), 4.4 (the anti-replay window), 5 (both envelopes and the
   validation order of 5.4, steps 1 to 6 and 8), every frame body of 6, 7, 8 and 12, and the
   Pyrsos-IM record of 10.2, from the spec text and not from the Python code. Decoding returns
   the frame or the action (discard, or discard with ERROR and its code) and the rule broken;
   encoding refuses anything the decoder would refuse, and every encoded frame decodes back to
   itself. It has no runtime dependency; `serde_json` is used by the tests only.
2. **Every golden vector.** The 29 valid frames decode to their fields and the fields, built by
   the test from the JSON alone, encode to the exact bytes; the 34 invalid frames get the
   stated outcome under the cited rule; the CRC check value, the Pyrsos-IM records, the
   anti-replay sequences and the callsign order all match.
3. **Agreement with the Python codec.** `tools/codec_diff.py` mutates the golden frames (bytes
   changed, removed and inserted, types swapped, mostly with a valid CRC) and feeds every one
   to both codecs: they must give the same verdict and, when accepting, encode the same bytes.
   The first run found three places where the two read the spec differently; each is now
   settled, and both agree on 550,000 mutated frames across five seeds.
4. **What the comparison settled** (clarifications for spec rev 10, no wire change):
   - A record frame on channel 0 or 255 gets ERROR 0x0003 only when it is otherwise valid; a
     truncated or overlong one is discarded like any other malformed frame (8.6, 7.1).
   - A DATAGRAM on channel 0 or 255 is discarded, without ERROR: those channels carry no
     application data (7.1, 7.8).
   - A refused channel carries no parameters: a SESSION_ACCEPT channel result or a
     CHANNEL_OPEN_REPLY with a nonzero status and parameter bytes is discarded (6.4, 7.1,
     "empty unless status 0").
5. **CI.** A ninth gate runs `cargo fmt --check`, `cargo clippy -D warnings`, the vector tests,
   and the comparison on 20,000 mutated frames; the nightly workflow compares 500,000. The
   toolchain is pinned in `rust-toolchain.toml` (1.100.0).
6. **The freeze.** With two independent codecs reproducing the full vector file, spec 1's
   condition is met: the wire format of sections 4 to 8, 10 and Appendix A is a public
   interoperability freeze. Spec rev 10 states it, together with its clarifications, none of
   which changes the wire.
