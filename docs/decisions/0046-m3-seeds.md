<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0046 The three session-scenario seeds

- Task: after T4.9 (decision 0045, point 10)
- Status: accepted
- Wire impact: none (two clarifications for the next revision)

## Findings

1. **S06 and S07, seed 322: repeated collisions, no defect.** Each station draws
   its retry jitter from its own generator, a fresh value per attempt, from the
   windows of spec 9.4 (3, 6, 12, 24, 48 s). On seed 322 the draws of the two
   stations fell close together four times running (2.4 and 1.6 s, 1.8 and 0.8,
   6.0 and 5.1, 10.3 and 9.2); with 672 ms of propagation delay neither heard the
   other's start, so every request collided and both setups failed after the retry
   limit. S06 meets the same case when the second station keys before the first
   one's carrier reaches it.
2. **How often.** Over 40,000 seeds each, S06 ended this way on 3 seeds and S07 on
   5, about 1 in 10,000. A model of the same process (both stations' jitter and
   channel-access backoff, a collision window of 0.5 to 0.9 s) gives 0.6 to 8 in
   10,000. The earlier clean 2,000-seed gate (0031) was within that rate.
3. **Seed 1338: a real defect.** S09 withdraws a session while its request is
   still unanswered (collisions had delayed it). The initiator ignored a local
   disconnect in REQUEST_SENT; the request was later accepted, and the session
   stayed open at both ends for ever, so the responder held one session too many
   in every later round.

## Decisions

4. **A request withdrawn before any answer** (REQUEST_SENT, local disconnect) closes
   at once, sends nothing and reports "cancelled". A SESSION_ACCEPT arriving later
   matches no request and changes nothing; the responder's accepted-idle deadline
   (spec 9.2) closes its side. Spec 9.1 lacks this row; rev 10 should add it.
5. **The glare scenarios state their outcome precisely.** One shared session, or,
   when no request of either station was ever heard, both setups reported failed
   after the retry limit with every invariant intact. A failure after any request
   was heard remains a problem. Random backoff makes repeated collisions rare but
   cannot exclude them; the catalogue's S07 wording ("backoff resolves within
   retry limit") should say so in rev 10. The backoff defaults stay as specified.
6. **S09 checks what it means.** Each session open at the responder is one its
   initiator holds open, at most one per initiator; a setup still retrying is open
   on neither side yet. *Corrected in 0098: with collisions in the
   channel, a responder may hold a session whose DISCONNECT it missed until its
   silence timeout; S09 checks one session per initiator in every round, and the
   responder against its initiators once settled.*
7. **Regression seeds.** S06 on 322, 8131 and 36170, S07 on 322, 2800, 6089, 24847
   and 36170, and S09 on 1338 stay as named tests.
8. **Two gates, two nightly steps.** The session scenarios (M3) and the record
   scenario (M4) run as separate steps, each reporting on its own.
9. **Evidence.** All session scenarios over 2,000 seeds: 0 problems. S06 and S07
   over 40,000 seeds and S09 over 7,800: 0 problems. The record scenario over 2,000
   seeds: 0 problems.
