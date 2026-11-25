<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0034 Record sender

- Task: T4.1
- Status: accepted
- Wire impact: none

## Decisions

1. **One machine per session.** `RecordSender` holds the session's outgoing
   records: their parts, the fragment indexes held by the peer, queued and ever
   on the air, attempts per part, the credit and the round-trip estimate. The
   runtime creates it when the session comes up, with the peer's maximum record
   size and credit from session setup and the link profile's MTU.
2. **Splitting.** A record whose RECORD_SINGLE frame fits the MTU (13 bytes of
   session envelope, 3 of channel and record ID) goes as one frame; any other is
   split into fragments of MTU minus 20 bytes, the last one shorter.
3. **Refusals before numbering.** An empty record, one above the peer's maximum,
   or one beyond 256 outstanding on the channel is refused locally
   (`RecordRefused`); it takes no record ID and nothing is sent.
4. **Credit.** New parts go out oldest record first, at most as many as the
   peer's credit; each RECORD_ACK sets the credit, and parts that were waiting go
   out when it opens. Retransmissions use none. T4.5 adds credit 0 probing.
5. **ACK timer per record, from the air.** `FrameSent` now carries the frame. When
   the polled last frame of a round is on the air, the record's ACK timer starts
   with the current timeout; the first ACK for a record not retransmitted gives a
   round-trip sample (Karn's rule). On timeout the estimate backs off and only
   parts that were on the air and are neither held nor still queued go again,
   POLL on the last.
6. **Not on the air.** `FrameNotSent` reports a frame whose burst failed, was
   cancelled or was dropped for a busy channel; the part is queued again at once
   and the attempt counts against its limit. A part sent 1 + 6 times without
   being held ends the record: "delivery unknown" if anything was on the air,
   "not sent" otherwise.
7. **Endings.** ACCEPTED and REJECTED end a record; RECEIVED stops fragment
   retransmission and waits for the final answer (polling it is T4.3 and T4.4,
   the lifetime bound T4.6). A closed channel ends its records REJECTED 0x03;
   the session ending ends the rest. The runtime collects every `RecordDone` and
   `RecordRefused` in `record_results`, and `send_record` returns the record ID.
