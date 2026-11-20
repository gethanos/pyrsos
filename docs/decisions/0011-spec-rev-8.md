<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0011 Spec rev 8: QSY earlier, codec open points settled

- Task: spec revision between T1.5 and T1.6
- Status: accepted
- Wire impact: none for valid frames; two new invalid vectors
  (X-BEACON-EMPTYLINK-001, X-RECORD-EMPTY-001); specification rev 8

## Context

QSY was planned for M9, after RF trials, although nothing in it needs a radio
to build or test: Pyrsos-SIM has retuning, clocks and timing errors to
inject. Moving it into the simulator milestone shows early how much moving
sessions off the discovery channel gains, and finds design faults while the
wire format is still easy to change. Decisions 0009 and 0010 also left eight
points of spec text open while writing the codec.

## Decisions

1. **QSY at M6.** QSY is built and tested on Pyrsos-SIM at M6. Q01 to Q05 move
   from M9 to M6, the M6 scenarios run with and without QSY, and the reference
   implementation claims the `qsy` extension when the M6 gate closes. QSY stays
   optional for v1 conformance and stays off on air until the M8 regulatory
   review clears automatic frequency changes and a link profile meets the
   timing bound; M9 keeps only enabling it on air.
2. **Field ranges and unassigned values** (5.4). Step 8 checks every field
   against its stated range, except the SESSION\_ACCEPT fields the initiator
   verifies (6.4, which now also lists the nonzero responder half). An
   unassigned value rejects the frame only where the receiver cannot act
   without knowing it: RESUME cause, RESUME\_ACK status, RECORD\_ACK entry
   status. Reasons and statuses are read as their generic value; ERROR codes
   and record reject reasons are kept.
3. **Reserved capability bits** are set to zero and ignored (5.6).
4. **TLVs** (5.7). A base type is known only where the table allows it. A
   known TLV with a bad value rejects the frame, critical or not. Repeated
   Link or Application profiles TLVs add to one list; the first locator is
   used. A critical application parameter that the profile does not
   understand refuses the channel (status 2, or CHANNEL\_CLOSE reason 1 for a
   reply), not the whole frame.
5. **A BEACON lists at least one link profile** (5.7, 6.1). An empty list makes
   "MUST be present" meaningless, and such a station cannot be called.
   New invalid vector X-BEACON-EMPTYLINK-001.
6. **RECORD\_SINGLE carries at least one byte** (7.2), like fragments and
   datagrams; no application has a use for an empty record. New invalid
   vector X-RECORD-EMPTY-001.
7. **RESUME transition ID** is 0 for link loss and the failed transition's
   nonzero ID for a QSY failure; anything else is invalid (8.3). Every QSY
   frame with transition ID 0 is invalid (12.2).
8. **ERROR is required in exactly two cases** (8.6): a record frame on channel
   0 or 255 (0x0003) and a record ID too far ahead (0x0005). Every other
   invalid session frame is discarded silently. CHANNEL\_OPEN for channel 0,
   255 or outside the opener's range gets status 5 (7.1).

## Code changes

The codec already behaved as points 2-4, 7 and 8 describe. Points 5 and 6 are
new rules: `decode_frame` discards both cases (rules "6.1" and "7.2"), and the
encoders refuse them.
