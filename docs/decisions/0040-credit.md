<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0040 Credit flow control

- Task: T4.5
- Status: accepted
- Wire impact: none (the computation and the update rule clarify spec 7.7 for the next revision)

## Decisions

1. **What credit counts.** On the wire credit stays one number: the new fragments
   the receiver will take now, a RECORD_SINGLE counting as one (spec 7.7).
   Retransmissions never use it.
2. **How the receiver computes it.** Free reassembly bytes divided by a full-size
   fragment (MTU minus 20 bytes). When every incomplete-record slot is taken, no
   more than the fragments the incomplete records still miss: enough for admitted
   records to finish, none for a new one. A reduction in credit therefore never
   keeps an admitted record from completing.
3. **Slots and bytes.** A slot is taken when the first fragment of a new
   multi-fragment record is accepted and freed when the record is complete or ends
   early (rejected, expired, its channel closed). A RECORD_SINGLE never takes one.
   A complete record keeps its bytes until the application answers.
4. **What the receiver advertises.** The credit of a RECORD_ACK or LINK_PROBE_REPLY
   counts from the moment that frame is on the air; until the first one, the
   credit from session setup. The runtime writes the receiver's current credit
   into every LINK_PROBE_REPLY, since the session machine that builds it knows
   none.
5. **The receiver's own limits still apply.** A new record arriving after the
   advertised credit is used up is dropped, not admitted and not acknowledged
   (F02). A new multi-fragment record arriving when no slot is free is dropped the
   same way rather than rejected, so its sender's retransmission is taken once a
   slot frees. Fragments of admitted records are always taken.
6. **How the sender applies it.** The credit of the frame with the newest sequence
   number wins, RECORD_ACK or LINK_PROBE_REPLY, in serial arithmetic; an older one
   arriving late changes nothing, while its ACK entries are still merged. New parts
   go oldest record first, so the parts of admitted records come before a new
   record's first.
7. **Credit 0.** The sender sends no new data and polls with LINK_PROBE, the waits
   doubling from the ACK timeout up to 60 s, until a reply or ACK opens the credit
   (F01).
8. **One burst queued at a time.** The sender hands the runtime at most eight new
   parts not yet on the air, and more as they go out, POLL on every eighth new part
   and on the last one when nothing more is ready. With a long queue of new data, a
   retransmission waited behind it for ten minutes and its record expired at the
   receiver after 300 s; with a short one, retransmissions and ACKs go out promptly.
9. **Evidence.** 270 records of 1,000 bytes with up to 16 in flight, alternately
   accepted and rejected, finish without a single REJECTED 0x84, nothing held and
   the receiver's credit back at its full value.
