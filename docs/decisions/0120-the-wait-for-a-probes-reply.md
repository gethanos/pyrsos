<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0120 The wait for a probe's reply starts when the probe has gone out

- Task: before T7.7
- Status: accepted
- Wire impact: none

## The defect

The initiator declares the link lost after three unanswered LINK\_PROBEs (spec 8.2). It started the wait
for each reply, 15 s, when it wanted to send the probe. On a channel that others use, or with the duty
cycle used up, the probe waits in the station's queue, and that time counted. The next probe joined it
there and counted as well. A good link could be declared lost while its probes had not been sent, or
while the peer was answering.

## Decisions

1. **The wait starts when the probe's job ends,** on the air or not, as the waits of a QSY transaction do
   (0102 point 1). Until then no other probe is made. This holds for the first probe of a session, which
   confirms it, and for every keepalive probe.
2. **A probe whose job ended without going on the air counts as a try.** The channel was then busy for the
   whole of the maximum deferral, or the burst failed, and three of those in a row are a reason to recover.
3. **A probe that never leaves the queue ends in recovery too,** after the silence timeout of spec 8.2, three
   keepalive intervals. The radio can hold a frame back for as long as transmission is inhibited, and a
   session must not wait for ever (spec 14.3, invariant 1). The shorter silence timeout under traffic, 120 s
   without a valid frame, is unchanged and usually comes first.
4. **The session machine hears of frames that were not sent,** as the record and QSY machines do.

## Not changed

The waits after SESSION\_REQUEST, RESUME and DISCONNECT still start when the frame is wanted. A RESUME that
waits costs an attempt, but recovery has a budget of 180 s that spec 8.3 fixes and that a later start would not
lengthen. DISCONNECT closes the session after its retries in any case. A SESSION\_REQUEST that waits can use up one
of its five attempts; whether that matters is for the many-station runs (T7.7) to show.

## Measured

A radio that holds a keepalive probe back for 50 s: before, the link was declared lost and had to resume; now the
probe is answered and nothing happens to the session.

The twelve stations of the many-station scenario on Pyrsos-SIM, the same seeds before and after, no
correctness problem in any run:

| | Seeds | Records accepted | Links declared lost |
| --- | --: | --: | --: |
| With QSY | 439 | 25,960 before, 25,865 now, of 26,340 | 767 before, 701 now |
| Without QSY | 109 | 4,876 before, 4,935 now, of 6,540 | 465 before, 396 now |

The differences in accepted records are within chance: -0.2 for each run, standard error 0.2, with QSY, and
+0.5, standard error 0.7, without. Most links lost there are lost for other reasons, above all collisions of
stations that do not hear each other. The gain is larger where bursts are longer; T7.7 measures it with
the times of a real modem.
