<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0012 Vector conformance runner

- Task: T1.6
- Status: accepted
- Wire impact: none; one informative field added to a vector (`value_hex`)

## Context

Spec 14 makes `vectors/pyrsos-v1-vectors.json` normative: a conforming
implementation reproduces every valid vector byte for byte and rejects every
invalid vector as stated. T1.4 and T1.5 checked the vectors per frame type;
T1.6 runs the whole file in one place, for C02.

## Decisions

1. **One runner, any codec.** `tests/vector_runner.py` checks the frame vectors
   against any object implementing the Guide 6.2 `Codec` contract and returns
   every problem as text rather than stopping at the first, so one run shows
   every disagreement. `tests/conformance/test_vectors.py` runs it against
   `FrameCodec`.
2. **Both directions from the fields.** A valid vector passes when decoding
   `frame_hex` gives the frame its fields describe and encoding that frame
   gives `frame_hex`. The expected frame is built by `tests/golden.py` from the
   JSON alone, never by the codec (spec 14.1). Earlier tests encoded the
   decoded frame, which cannot catch an encoder and decoder that agree on the
   same mistake.
3. **Outcomes are a closed list.** Each `expected` string maps to an outcome:
   "discard" and "discard silently" to a DISCARD, "discard; ERROR 0x0003" to an
   ERROR with that code, and "initiator fails setup" to a frame that decodes
   and re-encodes, because the initiator machine rejects it (spec 6.4, T3.1).
   A new string fails the run until it is added.
4. **Rules must agree, not match text.** The codec's rule must be one the vector
   cites (with "5.4 step N" read as "5.4/N"), or the 5.4 step that enforces it:
   step 4 for the envelope ranges of 5.5 and step 5 for the reserved flags of
   5.3. The outcome is normative; the rule makes misattributed rejections
   visible.
5. **Every section has an owner.** A test lists each top-level section of the
   file with the test or task that consumes it (C01, the callsign tests, T1.7
   for anti-replay, T5.1 for Pyrsos-IM records), so a new section cannot be
   silently ignored.
6. **The runner is tested against broken codecs**: one that accepts invalid
   frames, one that flips an encoded byte, one that cites the wrong rule, one
   that never asks for ERROR, and one that rejects everything. Each is reported.
7. **`value_hex` for skipped TLVs.** V-TLV-OPTIONAL-001 named its unknown TLV
   only by type, so no encoder could produce `frame_hex` from the fields. The
   entry now carries `value_hex`; the frame bytes are unchanged.
