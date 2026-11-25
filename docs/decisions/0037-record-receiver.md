<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0037 Record receiver

- Task: T4.2
- Status: accepted
- Wire impact: none (a clarification of spec 7.2 rule 5 for the next revision)

## Decisions

1. **One machine per session.** `RecordReceiver` holds, per channel, the newest
   record ID, the IDs seen within the window, the incomplete records and the
   finished ones with their final status; per session, the bytes it holds. The
   runtime creates it when the session comes up, with this station's declared
   maximum record size, opens channels as the channel machine reports them and
   closes them on `ChannelClosed`.
2. **Window rule 5, clarified.** Spec 7.2 calls an ID "older and no longer
   tracked" stale. Read literally, a record whose frames arrive after those of a
   newer record (record 6 before record 5) is discarded, and every retry of it
   again, so it can never be delivered; the spec's own remark that a correct
   sender never triggers rule 5 assumes in-order arrival. The receiver therefore
   remembers which IDs within 256 of the newest it has seen: an unseen one is a
   new record, a seen one that is neither incomplete nor cached is stale. This
   needs no wire change; spec rev 10 should state it.
3. **Order of checks** for a record frame: the channel is open (else REJECTED
   0x03); the window (in progress, finished, new, too far ahead with ERROR 0x0005,
   stale); for a new fragmented record a count above the maximum record size
   (REJECTED 0x01, before any allocation) and the incomplete-record limit
   (REJECTED 0x84); then for each fragment a different count or different bytes
   for a held index (REJECTED 0x02), the running total above the maximum
   (REJECTED 0x01) and the session's reassembly budget (REJECTED 0x84).
4. **Exactly once.** A complete record is handed to the application once
   (`RecordComplete`) and its status becomes RECEIVED. A repeated fragment or
   single, or any frame of a finished record, changes nothing but marks the
   record for the next RECORD_ACK, which reports its final status again.
5. **Bounds.** At most 8 incomplete records and 256 KiB of held bytes per
   session, 256 finished records cached per channel, IDs seen kept only within
   the window. A complete record's bytes stay counted until the application
   answers (T4.4 releases them), the reading agreed for the credit rules of T4.5.
6. **Expiry and endings.** An incomplete record without progress for 300 s ends
   REJECTED 0x84, retryable. A channel that closes ends its incomplete records
   REJECTED 0x03 (H02, receiver side). The session ending discards everything.
7. **Changes for acknowledgement.** Every status change is listed, newest first,
   for the RECORD_ACK aggregation of T4.3.
