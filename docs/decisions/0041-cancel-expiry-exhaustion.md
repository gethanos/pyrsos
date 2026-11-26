<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0041 Cancel, expiry and retry exhaustion

- Task: T4.6
- Status: accepted
- Wire impact: none

## Decisions

1. **Cancel at the sender.** `CancelRecord` (the runtime's `cancel_record`) stops a
   record. If no part was ever handed out, it ends at once as "not sent". Otherwise
   the sender stops all fragment retransmission and polling, sends RECORD_CANCEL
   with POLL, and waits: ACCEPTED or REJECTED ends the record with that outcome,
   while PARTIAL and RECEIVED entries change nothing. An unanswered RECORD_CANCEL
   is sent again at doubling waits, up to 6 times, then the record ends "delivery
   unknown".
2. **Cancel at the receiver** (spec 7.6). An incomplete record is discarded, its
   bytes and slot freed. A record the application holds but has not answered ends
   REJECTED 0x05, its bytes released, and the application is told
   (`RecordWithdrawn`); a later answer is ignored. An accepted or rejected record
   keeps its status. A record never seen is remembered as REJECTED 0x05, so late
   fragments of it are reported, never delivered. The same window checks as for
   record frames apply. The answer is a RECORD_ACK at once.
3. **Expiry.** A record may carry the application's expiry (`expires_in_ms`). When
   it passes, the record is cancelled exactly as above (spec 7.9).
4. **Retry exhaustion.** A fragment sent 1 + 6 times without being held ends its
   record "delivery unknown" (R12); local failures keep their own limit (0035).
5. **Exactly one ending per record.** A record leaves the sender's table when it
   ends, with all its timers cancelled, so a late ACK, a late timer or a channel
   closing afterwards finds nothing. A test races a channel close against an
   ACCEPTED in both orders: one `RecordDone` each time, the first to arrive.
