<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0107 Pacing the record sender on a shared channel

- Task: T6.6
- Status: proposed
- Wire impact: none

## Context

When several sessions share one frequency, the record sender keeps its pace whatever happens
to its frames. Each ACK timeout sends the missing parts again after the same wait, and new
records start as soon as credit allows. Lost frames cause more traffic, more traffic causes
more losses, and with more than a few busy sessions on one channel the retransmissions take
it over. In the many-station scenario of decision 0105 on one channel (seeds 1 to 10), the
current sender has 363 of 400 records accepted at four pairs, 356 of 500 at five and 291 of
600 at six, with the channel carrying up to 1.33 times its own time in transmissions.

The sender's feedback cannot tell why a frame went unanswered. Noise on a link used by two
stations alone and collisions between sessions both end in an ACK timeout. Pacing on ACK loss
alone slows a lone pair on a noisy channel without helping it: in the records scenario of M4
(two stations, loss up to 15%, 40 seeds) it made the slowest record take 37.4 minutes instead
of 12.8. The station has a second observation of its own: the frames it decodes from
stations it has no session with. A lone pair hears none.

This decision paces new data and resend timing only when both observations point to
contention. Reliability, channel access and QSY are unchanged.

## Decisions

1. **Loss estimate, per session sender.** Each session's record sender keeps an estimate L,
   from 0 to 1, starting at 0. It changes only on two transitions of the sender:
   - **Missing feedback raises it.** When a record's delivery ACK timer expires and the
     sender acts on it, by sending parts again or by ending the record after its last try,
     L becomes L + (1 - L) / 4. A timer the sender ignores changes nothing: one that was
     cancelled or is stale, one that fires while the session recovers (spec 8.3), or one for
     a record that is already RECEIVED, being cancelled or no longer outstanding.
   - **Feedback lowers it.** The first RECORD_ACK entry that answers a record's current
     round, while that record's delivery ACK timer runs, makes L become 3L / 4. Cancelling a
     record ends its delivery wait, so the answer to a cancel lowers nothing. A record's
     round is the parts of that one record sent since its previous ACK wait, so one ACK frame
     that answers three records answers three rounds. Further entries for the same record
     before it is sent again, duplicate ACKs and entries for records that are no longer
     outstanding change nothing.

   A timeout means only that feedback is missing; the record may have arrived and its ACK
   been lost. Loss is sustained when L is at least 0.4, which two timeouts in a row from
   L = 0 reach.
2. **Shared channel, per station.** The runtime counts a decoded frame as another station's
   when it belongs to none of the station's sessions: a session frame by its Session ID (open
   or closed sessions), a discovery frame by its source callsign (any open session's peer).
   Frames the station could not decode are never counted, since they may be its own peer's.
   The channel is shared while such frames took at least 1% of the last 300 s on the
   station's current frequency, each counted at its airtime in the robust mode, which bounds
   it from above. A retune clears what was heard, since it belongs to the frequency the
   station leaves: a pair that moves to a quiet working frequency is not paced for traffic it
   heard on the calling frequency. The runtime tells each record sender whether the channel
   is shared before every timer that fires, every report of a frame on the air or not sent,
   and every end of a link pause, so every pacing decision uses current information. A
   station that hears no other station never counts as shared, so a lone pair behaves
   exactly as before this decision.
3. **Congestion window on new parts.** A session has no window until its sender acts on an
   ACK timeout while the channel is shared and loss is sustained. Then W becomes
   max(1, floor(min(W, F) / 2)), where F is the number of its parts in flight (no window
   counts as infinite). The window shrinks once per episode: another timeout shrinks it again
   only if that record's ACK wait started after the last decrease. Each answered record round
   adds 1 / W, about one part per window of answers; when W reaches the credit the peer
   advertised in session setup, the window is removed. With a window, a new part starts only
   while fewer than floor(W) parts are in flight. A part is in flight from when it is first
   handed to the runtime until the receiver reports it held, or its record is RECEIVED or
   ends; of a record being cancelled, only the parts that went on the air count. The count
   is derived from the records each time, so no event adds or removes a part twice, and
   sending a part again does not add to it. Whenever a part leaves the count,
   including when a record ends without an ACK, new parts that now fit start at once, so a
   waiting record is never left behind. When W falls below the count, nothing in flight is
   cancelled, withdrawn or delayed. Retransmissions are never held back by W and
   keep their place ahead of new data (spec 7.9). Credit (spec 7.7) still applies.
4. **Resend wait on a shared channel.** While the channel is shared, a round's delivery ACK
   timer runs for T = B x (1 + 3 x L x U), where B is the wait of spec A.4, L is read when
   the timer starts and U is uniform from 0 to 1, drawn from the run's seeded randomness
   (decision 0023). Otherwise T = B, as before. A delivery wait that starts afresh when a
   link pause ends (spec 8.3) is paced the same way. A running timer is not changed later. B keeps
   its bounds of 3 to 60 s, so a round waits at most 240 s; the retry limit of spec 7.6 is
   unchanged, so every part keeps all its tries and a record still ends after a bounded
   time. Only the delivery ACK wait changes; the wait for a final status after RECEIVED, the
   credit probe and the cancel wait keep their timing.
5. **Provisional constants.** The loss step of 1/4, the sustained level of 0.4, the stretch
   factor of 3, the 300 s window and the 1% share are first values, measured as a set and
   not tuned. They change only with a comparison on the same seeds.
6. **Measured effect (simulation, same seeds, current sender against this decision).**

   | One channel, seeds 1 to 10 | Current sender | This decision |
   | --- | --- | --- |
   | 2 pairs, records accepted | 200 of 200 | 200 of 200 |
   | 3 pairs | 294 of 300 | 295 of 300 |
   | 4 pairs | 363 of 400 | 383 of 400 |
   | 5 pairs | 356 of 500 | 407 of 500 |
   | 6 pairs | 291 of 600 | 415 of 600 |
   | 5 and 6 pairs, smallest share of one pair's records accepted | 0% | 20% |
   | 6 pairs, highest channel occupancy | 1.33 | 0.96 |
   | 6 pairs, airtime against first sends | 4.0 | 3.0 |
   | 6 pairs, records never started | 38 | 0 |
   | 6 pairs, 90th percentile delivery time | 5.2 min | 9.6 min |

   The M4 records scenario (two stations, 40 seeds) and both constructed topologies with
   one-way hidden paths (a chain of six pairs and a star at one receiver) give the same or
   nearly the same results as the current sender. No run broke an invariant of spec 14.3.
7. **What it does not do.** It prevents no collision, including those between stations that
   cannot hear each other, and it does not reach the 0106 reliability targets beyond three
   pairs on one channel. It gives no pair an equal share: at five and six pairs some pair
   still had only a fifth of its records accepted. Records arrive later under contention. Each session paces
   only itself, from its own observations and its station's, and nothing new goes on the
   air.
8. **Specification.** A.4 gains the stretch of point 4. Spec 7.6 states that resend waits on
   a shared channel depend on the session's loss estimate. Spec 7.7 adds the window of
   point 3 beside credit. Frames, record semantics and outcomes are unchanged.
9. **Verification.** Each point has a state-machine or runtime test that fails on the current
   sender, including the in-flight count: a part leaves it once when held, a resent part
   does not add to it, a record that is RECEIVED or ends removes all its parts, and a
   repeated hold or ACK removes nothing more.
10. **Scope.** This decision paces the record sender only. Channel access, discovery and QSY
    coordination, signals sharing one passband, fair sharing between pairs and reservation
    by the receiver are separate questions.
