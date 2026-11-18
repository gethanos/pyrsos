<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0007 Envelopes and the codec's share of validation

- Task: T1.3
- Status: accepted
- Wire impact: none

## Context

T1.3 adds `codec/envelopes.py`: both envelopes, flags and validation steps 1
to 6 of spec 5.4. Some of those steps need state the codec does not have
(`DecodeContext` carries only the MTU and the discovery maximum), and step 1
has to choose a length bound before the frame is known to be valid.

## Decisions

1. **Split of spec 5.4 between codec and transport.** The codec performs the
   stateless checks: length (1), CRC (2), version (3), known type in its range
   (4), reserved flags (5), callsign lengths and representation and the
   broadcast rule (6). The transport keeps what needs a session or the
   station's identity: whether a known type was negotiated (4: QSY frames,
   DATAGRAM), the destination is this station, Session ID lookup and DIR (6),
   and anti-replay (7). The order changes only which check discards a frame
   with several faults, never whether it is discarded, and no response
   depends on it. The Codec docstring in Guide 6.2 and `interface.py` now
   says so.
2. **Step 1 bound from the type byte.** The type byte (offset 1) selects
   the discovery maximum or the session MTU before the CRC is checked. A
   corrupted type byte can only change which step discards the frame. Type
   0x00 is in neither range (spec 5.5); it takes the discovery bounds and is
   discarded in step 4.
3. **No copy before validation.** `decode_envelope` returns `RawFrame` with
   the header and a read-only `memoryview` of the payload, so nothing is
   allocated for the payload before steps 7 and 8 (spec 5.4). An oversized
   frame is rejected before its CRC is computed.
4. **Rule strings.** `DecodeError.rule` is `"5.4/<step>"`, `"4.1"` for an
   invalid callsign length or representation, `"5.1"` for a broadcast that is
   not a BEACON, and `"5.4/6"` when the callsign lengths run into the CRC.
   Every envelope rejection is a silent discard; ERROR belongs to step 8.
5. **Experimental types are unknown.** Types 0xF0-0xFF are local only (spec
   5.5) and this codec defines none, so they are discarded in step 4 like
   any unassigned type.
6. **Encoder refuses what the decoder would reject.** `encode_envelope`
   raises `ValueError` for an unknown type or one from the other envelope,
   an out-of-range sequence or Session ID, a non-canonical callsign, or a
   broadcast that is not a BEACON. It does not check the MTU, which belongs
   to the sender's profile.
7. **C05 is completed by the body codecs.** Truncated and trailing payload
   bytes are a step 8 rule. The C05 test covers the envelope cases now
   (short frame, above MTU and discovery maximum, callsigns overrunning the
   frame, rejection before allocation); T1.4 adds X-TRAILING-001 (RESUME) and
   T1.5 X-TRUNC-001 (LINK\_PROBE) to the same test. Guide section 8 says so.

## Open point for the specification

Spec 5.1 allows broadcast only for BEACON, and the 6.1 heading reads
"BEACON (0x01, broadcast)", but no rule forbids a BEACON with a destination.
The codec accepts and round-trips one rather than inventing a rule. If
directed beacons should be invalid, spec 5.1 should say so and an invalid
vector should be added.
