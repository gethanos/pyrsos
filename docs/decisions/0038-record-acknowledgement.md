<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0038 RECORD_ACK, POLL and piggybacking

- Task: T4.3
- Status: accepted
- Wire impact: none (two clarifications of spec 7.4 and 7.6 for the next revision)

## Decisions

1. **When the receiver acknowledges.** A record frame from the peer with POLL set
   is answered with a RECORD_ACK reporting every change not yet reported. A
   LINK_PROBE from the peer is answered with a RECORD_ACK when anything is open:
   unreported changes, incomplete records, records still with the application,
   and final statuses decided in the last 300 s. Nothing open sends nothing.
2. **Entries.** Newest change first; at most 16 entries and the MTU per frame,
   further entries in further frames. A PARTIAL entry starts at the first missing
   fragment rounded down to a multiple of 8 and covers up to 256 fragments, never
   past the count. *Corrected in 0118: it ends at the last fragment held and starts as
   early as 256 fragments allow.* RECEIVED, ACCEPTED and REJECTED entries for finished records.
3. **Changes leave the list on the air.** A change stays listed until a RECORD_ACK
   reporting the record's current entry is on the air; one superseded meanwhile
   stays listed. A lost ACK is repaired by the next poll.
4. **Piggybacking.** The newest RECORD_ACKs of a session replace any still waiting
   in the transmit queue, so the latest state rides the next burst and an old ACK
   never goes out behind a newer one.
5. **Final status after RECEIVED.** A sender holding RECEIVED waits for ACCEPTED or
   REJECTED and, when the wait times out, asks the session for a polled LINK_PROBE,
   up to 6 times with doubling waits, then ends the record "delivery unknown".
   Either side may poll; the initiator now answers a responder's LINK_PROBE too.
   Repeating recent final statuses to a probe is what makes this poll useful:
   spec 7.6 lets the sender poll, and 7.4 should say what such a poll is answered
   with (spec rev 10).
6. **The peer has the floor after a POLL.** After any polled frame is on the air
   the station holds its queue for up to 4 s (the 300 ms guard, 1 s to answer, one
   robust burst), and gives the floor back 300 ms after the first frame heard.
   Without this, a sender kept transmitting over the answers it asked for, and
   final ACKs were lost to its own deafness.
7. **Application answer.** The receiver takes the application's answer to a
   RECEIVED record (`answer_record` in the runtime): ACCEPTED, or REJECTED with the
   application's reason (0x10 if none given), releases the record's bytes and
   reports it at once. T4.4 adds the application timeout and the delivery path.
8. **Credit for now.** RECORD_ACK carries the free reassembly bytes counted in
   full-size fragments. T4.5 completes the credit rules.
9. **Evidence.** Over 60 seeds of a channel with 15 % loss, 10 % duplication,
   reordering and jitter, five records each, every record reached the
   application exactly once and its sender learned ACCEPTED.
