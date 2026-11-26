<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0045 Pyrsos-SIM rate control and the M4 gate

- Task: T4.9
- Status: accepted
- Wire impact: none (A.5 clarifications for the next revision)

## Decisions

1. **Where rate control lives.** Below Pyrsos, in the Pyrsos-SIM link profile
   (`adapters/sim/rate.py`), as A.5 places it. The simulated adapter runs it when a
   run turns it on (`rate_control`): rate bursts carry no addresses, so it serves a
   two-station link; several links per station belong to M6.
2. **Modes and SNR.** Each delivery carries an SNR from the channel model (`snr_db`,
   optionally varying per burst); a data burst in a mode decodes only at or above
   the mode's target (mode 1: 3 dB, mode 2: 9 dB), else it is sensed and lost.
   Control frames always go in mode 0; record fragments, retransmissions and
   datagrams go in the link's data mode. Rate control never reorders the queue: it
   changes the mode of a burst, not which frame goes next.
3. **A.5 as specified:** upshift after 8 good bursts at the next mode's target and
   3 bursts since the last change; downshift after 2 undecodable bursts or an SNR
   3 dB under the current target; RATE_REQUEST, RATE_ACCEPT, the first burst in the
   new mode, RATE_CONFIRM; at most 2 data bursts in an unconfirmed mode, at most 3
   requests; duplicates answered from the cache.
4. **A lost RATE_CONFIRM** (clarification): the receiver repeats it with each of
   the next 2 bursts it decodes in the new mode, and a sender takes a confirmation
   for the change it accepted last even after falling back. The mode a sender uses
   is therefore always one its receiver confirmed, or a pending one for at most two
   bursts. The receiver's own estimate of the sender's mode can lag after a lost
   confirmation; it affects only when it asks for the next change.
5. **Rate bursts and the transmit controller.** The simulated modem keys its own
   rate bursts, and the simulation grant covers one ahead of a job. A real
   adapter's own bursts go through the transmit controller; that is settled with
   the first real modem (M7).
6. **Two sender fixes the gate found.** The ACK wait now starts when nothing of a
   record is left in the queue, in whatever order its parts went out; before, a
   local failure moved the "last part" mark backwards and a record could wait for
   ever. A part dropped from the queue that the peer already holds no longer
   stays counted as queued.
7. **The M4 scenario.** Records both ways over loss up to 15 %, duplication,
   reordering, jitter and an SNR of 1 to 14 dB varying per burst, with each
   application rejecting every fifth record. Every run checks invariants 1, 2, 3
   (ACCEPTED only after the application accepted, nothing delivered twice), 5, 6,
   7, 9 (no new fragment beyond credit) and 10 (as above, mode 0 usable
   throughout: every record ends). Invariant 4 has nothing to act on with
   Pyrsos-SIM, which has no link ARQ; K01 and K03 check it on the fake adapter.
8. **Gate.** 2,000 seeds of the record scenario: 0 problems. K04 passes. The
   conformance gate enforces M4: 53 required IDs.
9. **Strict priority is a policy.** Lanes are strict priority, fairness holds
   within a lane, and degraded link quality pauses bulk and normal on purpose
   (decision 0044).
10. **Session scenarios at 2,000 seeds.** Rerun for this gate, S06 and S07 fail on
    seed 322 (the two requests collide five times running) and S09 on seed 1338 (a
    stale session at the responder while its peer reconnects). Bisection places
    them at the session-sequence fix of T4.2 (0036), which changed the random
    streams; neither involves the record layer. *Resolved in 0046: repeated
    collisions on 322, a real defect on 1338.*
