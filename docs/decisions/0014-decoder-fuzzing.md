<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0014 Decoder fuzzing and the M1 gate

- Task: T1.8
- Status: accepted
- Wire impact: none

## Context

Spec 15.2 closes M1 when C01 to C09 and A01 to A04 pass and "fuzzing finds no
crash or unbounded allocation"; Guide 8 sets the budget at 100,000 cases per
decoder. Guide 7.3 asked for structured fuzzing in CI and a nightly campaign,
but did not say how allocation is measured or what bound applies: the
literal "allocation above the frame size" cannot hold in Python, where a
decoded frame is a set of objects larger than its bytes.

## Decisions

1. **Decoders fuzzed**, one test each: `decode_callsign`, `decode_envelope`,
   `decode_frame` for discovery and for session frames, `decode_body` for every
   frame type with payloads up to 2 KiB (beyond any MTU, so growth with size
   shows), and the TLV decoders (`split_tlvs`, BEACON TLVs, parameter blocks,
   session TLVs). The anti-replay window decodes nothing; its property tests
   (decision 0013) run in the same nightly job.
2. **Inputs that reach the parsers.** Random bytes almost never pass the CRC,
   so each test also draws frames resealed with a valid CRC around random
   payloads and golden vectors with one to four bytes changed, inserted or cut
   and the CRC recomputed; the TLV test also draws well-formed TLV lists with
   near misses. `--hypothesis-show-statistics` shows the spread of outcomes:
   every rejection rule of the decoder appears, and a share of cases is
   accepted.
3. **Oracle.** Each case ends in `DecodeError` or a result that re-encodes to
   the same bytes; any other exception is a crash. Each case has a 500 ms
   deadline, so a hang fails.
4. **Allocation bound.** `tracemalloc` measures the peak allocated during the
   call. The bound is 4 KiB plus 128 bytes per input byte. Valid frames peak
   at about 3.5 KiB; the per-byte allowance covers inputs made of tiny TLVs,
   where two wire bytes become a `Tlv` object and its value. A decoder that
   trusted a 16-bit length or count would allocate 64 KiB or more, above the
   bound for any frame up to the MTU; a test proves the oracle catches such a
   decoder. This replaces "above the frame size" in Guide 7.3.
5. **Budgets.** CI runs 1,000 cases per decoder (about 20 s per Python
   version). `.github/workflows/nightly.yml` runs 100,000 per decoder through
   `PYRSOS_FUZZ_EXAMPLES`, and the other property tests with the `nightly`
   Hypothesis profile (10,000 cases, no deadline).
6. **Regressions** found by fuzzing are kept as `@example` inputs on the test
   that found them.
7. **M1 is enforced.** `enforced_milestone` in the conformance catalogue is
   now "M1", so CI gate 7 requires one passing test for each of C01 to C09 and
   A01 to A04 on every pull request.

## M1 gate run

Run on 2026-11-21 against this patch, on Python 3.13, as ten chunks of 10,000
cases per decoder with Hypothesis seeds 1 to 10, so each chunk can be
replayed with `PYRSOS_FUZZ_EXAMPLES=10000 pytest <test> --hypothesis-seed=<n>`:

| Decoder test | Cases | Failures |
| --- | --- | --- |
| `test_fuzz_decode_callsign` | 100,000 | 0 |
| `test_fuzz_decode_envelope` | 100,000 | 0 |
| `test_fuzz_decode_frame_discovery` | 100,000 | 0 |
| `test_fuzz_decode_frame_session` | 100,000 | 0 |
| `test_fuzz_decode_body` | 100,000 | 0 |
| `test_fuzz_tlv_decoders` (four decoders per case) | 100,000 | 0 |

No crash, no case over the deadline and no allocation over the bound. With
C01 to C09 and A01 to A04 passing, the M1 gate of spec 15.2 is met. The
nightly job repeats the campaign with fresh random inputs every day.
