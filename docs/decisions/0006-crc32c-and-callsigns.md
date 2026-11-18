<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0006 CRC-32C and callsigns

- Task: T1.2
- Status: accepted
- Wire impact: none

## Context

T1.2 adds `codec/crc32c.py` and `codec/callsign.py` (Guide 5 layout). Guide 6
does not list their signatures, so the choices that later codec tasks depend
on are recorded here.

## Decisions

1. **Accelerator only after a self-check.** The optional `crc32c` package
   (`pyrsos[fast]`) is used only when, at import, it reproduces the spec 4.3
   check value and a split computation that continues from a previous value.
   Otherwise, and when it is missing or raises, the pure-Python table-driven
   path is used. `pyrsos.codec.crc32c.BACKEND` names the path in use. A wrong
   native module must never decide which frames are discarded.
2. **zlib-style continuation.** `crc32c(data, value=0)` continues from a
   previous result, like `zlib.crc32` and the `crc32c` package, so both paths
   share one signature.
3. **Frame helpers.** `append_crc` adds the CRC big-endian (spec 1, 4.3);
   `crc_ok` checks it. The envelope decoder (T1.3) uses `crc_ok` for
   validation step 2 after its own length check (step 1).
4. **No package-level `crc32c` function.** `pyrsos.codec` re-exports
   `append_crc` and `crc_ok` only: a function named `crc32c` on the package
   would shadow the `pyrsos.codec.crc32c` submodule. Raw CRCs come from
   `pyrsos.codec.crc32c`.
5. **Callsigns without their length byte.** The discovery envelope puts both
   lengths before both callsigns (spec 5.1), so `encode_callsign` and
   `decode_callsign` handle the characters only, and `valid_callsign_length`
   lets envelope decoders reject a length byte before reading (spec 5.4).
6. **Decode rejects, encode refuses.** `decode_callsign` raises
   `DecodeError("4.1", DISCARD)`; the vectors expect a plain discard both in
   discovery frames and in DISCONNECT. `encode_callsign` raises `ValueError`
   and never repairs input (no uppercasing), because a non-canonical callsign
   reaching the encoder is a caller bug.
7. **Ordering only on canonical callsigns.** `compare_callsigns`,
   `lower_callsign` and `callsign_key` compare ASCII bytes, which gives the
   spec 4.1 order including "shorter prefix is lower", and raise `ValueError`
   for non-canonical input so a glare decision (spec 6.7) never runs on an
   invalid identity.

## Open point for the specification

Spec 4.1 forbids a trailing `/`, and the code rejects it, but the C06 row of
spec 14.4 lists only length 0 or 13, `//`, leading `/` and lowercase, and no
invalid vector has a trailing `/`. Adding the case to C06 and an
`X-CALLSIGN-TRAIL-001` vector would change the spec text and the vector counts
in 14.1, so it is left for a spec revision rather than done inside this task.
