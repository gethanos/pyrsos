<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0039 Application path, and the ACK wait for every record of a round

- Task: T4.4
- Status: accepted
- Wire impact: none

## Decisions

1. **Handlers.** An application registers a handler for its profile with
   `register_application`. Every complete record on a channel of that profile is
   handed to it once, as a `ReceivedRecord` (session, peer, channel, profile,
   record ID, bytes). The handler answers at once with an `Answer`, or returns
   nothing and answers later with `answer_record`.
2. **What ACCEPTED means.** The application took responsibility for the record,
   durably where its profile requires (spec 7.5; Pyrsos-IM commits the message and
   its duplicate-suppression state first). It never means that a person read it.
3. **Timeout.** A record still RECEIVED 30 s after it was complete ends REJECTED
   0x84, retryable, and is reported at once (spec 7.5). A record on a channel with
   no handler waits for `answer_record` or the timeout. An answer cancels the
   timer; a timer after an answer changes nothing.
4. **Release.** Both ACCEPTED and REJECTED release the record's bytes. A stream of
   270 records of 1,000 bytes, alternately accepted and rejected, ends with nothing
   held and the receiver's credit back at its full value, beyond the 256 KiB
   reassembly budget.
5. **Fix: the ACK wait of every record in a round.** When credit opened for
   several records at once, only the round's last frame carried POLL, and the ACK
   timer started only on a POLL frame; the other records of the round never
   started their wait and could stall for ever. Each record's ACK wait now starts
   when its own last part of the round is on the air. One POLL still answers the
   whole round, since the RECORD_ACK aggregates.
6. **POLL every 8 frames.** A round of many frames polls on every eighth frame and
   on the last, the most a Pyrsos-SIM burst carries (A.1). The peer thus gets the
   floor at least every eight frames to send its ACKs; without it, a long train
   kept the peer's channel busy beyond its 30 s deferral and its ACKs were dropped.
7. **For T4.5.** Several records in flight at once can exceed the receiver's eight
   incomplete-record slots when fragments are lost, and the extra records end
   REJECTED 0x84. The credit rules of T4.5 must keep new records within the free
   slots while letting started records finish. Until then the long stream sends
   one record at a time.
