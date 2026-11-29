<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0072 The record lifecycle: endings, closures, outages and deadlines

- Task: after 0.1.0 (external review, findings 8, 12, 62, 71, 72, 73, 80; decided with the reviewer)
- Status: accepted
- Wire impact: none; specification revision 12 says it (7.1, 7.3, 8.3)
- Refines: 0033, 0041

## Decisions

1. **A finished record leaves nothing queued.** `RecordSender._finish` is the one way a record
   ends, and it now withdraws every frame of the record still waiting for the channel, whatever
   ended it: a final ACK, local failures, a channel closing, the session ending. A frame already
   with the modem finishes; its outcome then finds no record and changes nothing.
2. **What a channel close does (spec 7.1).** At the receiver, every record not yet decided
   (incomplete, or complete and still with the application) ends REJECTED 0x03; its bytes are
   released and the application is told it was withdrawn, so a late answer finds nothing. A
   record the application already accepted stays ACCEPTED: a close never undoes an acceptance.
   At the sender, a record of which nothing was handed out ends REJECTED 0x03; one with any part
   on the air, or handed out with its outcome not yet known, ends DELIVERY_UNKNOWN, because the
   receiver may have accepted it. The sender cannot tell a part waiting in the runtime's queue
   from one already with the modem, so it counts both; Pyrsos-IM retries either way, and the
   receiver's duplicate store keeps one copy. No record state outlives its channel.
3. **An outage spends no retries (spec 8.3).** When a session enters link recovery, the runtime
   tells its record sender (`LinkPaused`): the acknowledgement, final-status, cancel and credit
   timers stop, a late firing changes nothing, and record state and the retries already spent
   are kept. On resume (`LinkResumed`) each record's timer starts afresh. A record's expiry is its
   application's deadline and keeps running throughout.
4. **A record never goes out after its expiry.** A record whose deadline has already passed is
   refused before it is numbered. Every data frame carries its record's deadline into the
   transmit queue (`not_after_ms`), and the queue never picks a frame at or after it, so no
   queue delay can send an expired record; its expiry timer then withdraws it.
5. **Records with the application are never evicted.** The finished-record cache keeps the
   newest 256 entries, but only final statuses (ACCEPTED, REJECTED) are forgotten beyond it; a
   record still with the application stays until its answer or timeout releases its bytes. One
   function, `_settled`, now owns the cache and its bound for every path that records a status.
6. **An expired incomplete record stays 0x84** (finding 9, not changed): the receiver stopped
   holding fragments that made no progress, which is its resources, not the sender's deadline;
   spec 7.3 now says so. Changing it to 0x05 would make Pyrsos-IM fail a message nobody refused.
7. **Channel-number reuse** (records starting at zero on a reused number, findings 60 and 61)
   belongs to the channel lifecycle, next: this decision makes sure nothing queued or timed of
   an ended record survives into it.
