<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0102 QSY waits and the COMMIT delay

- Task: T6.4
- Status: accepted
- Wire impact: none

## Context

Building the machines of decision 0101 showed four places where its lifecycle contradicts
itself or can leave a station waiting without end. The delay of point 12 is shorter than the
COMMIT repeats of point 3: the smallest delay spec 12.3 allows for three retries is about 19 s
with the simulator's robust bursts, while three repeats one response wait (15 s) apart need
45 s. The initiator's table has no row for the transition instant arriving while it is still
repeating COMMIT. A response wait that ends while the last COMMIT still waits in the queue
cannot tell whether any COMMIT will reach TX completion. And the responder's accepted wait
never starts when no ACCEPT ever goes out, so it stays in `Phase.QSY` with its silence timer
stopped after the initiator has given up.

## Decisions

1. **Waits start when a frame's job ends.** Every response wait of a QSY transaction, after
   PROPOSE, COMMIT or ACCEPT, starts when the runtime reports the frame's job ended: on the air
   (TX completion) or not (failed, cancelled or dropped, decision 0033). The runtime reports
   one or the other for every frame it is handed, so when a wait ends no frame of the
   transaction is in flight. Job completion and transmission stay distinct: a job that ended
   without going on the air starts the wait and counts as a try, and fixes no instant.
2. **The accepted wait** starts when the job of the responder's first ACCEPT ends, sent or not,
   and keeps its length from 0101 point 6. The first ACCEPT answers the first PROPOSE the
   responder heard, never earlier than the initiator's first, so the wait still covers an
   initiator that receives an ACCEPT only after its last PROPOSE.
3. **The delay covers the repeats.** The COMMIT delay is the COMMIT retries times the response
   wait, plus one COMMIT airtime and the retune and settle margin of 0101 point 12, rounded up
   to 100 ms: about 50 s in simulation. It meets spec 12.3, which sets a minimum. T6.5 tunes
   the timing values. *Corrected in 0103: each repeat follows the previous COMMIT's job end by a
   response wait, so each takes a response wait and a COMMIT airtime; the delay is the COMMIT
   retries times both, plus one COMMIT airtime and the margin: 57 s in simulation.*
4. **The instant ends the repeats.** A new initiator row: COMMIT_SENT, the transition instant:
   stop repeating COMMIT, `Retune(candidate)`, RETUNING. Slow channel access can still delay
   the repeats past the instant, and the transition policy of spec 12.3 moves on schedule.
5. **Who sends RESUME.** After a failed rendezvous the initiator's QSY machine hands the session
   back, and the session machine sends every RESUME, the first included, with cause 1 and the
   transition ID; its recovery rules repeat it. On the air this is what 0101's table describes.

Decision 0101 points 3, 6 and 12 and its initiator table carry correction markers.
