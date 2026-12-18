<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0098 Collisions and capture in the simulator channel

- Task: T6.1
- Status: accepted
- Wire impact: none

## Context

Decision 0097 fixed the channel model for many stations. Building it showed two points where
the note needed refining, and settled how the model is exposed to the simulated adapter.

## Decisions

1. **Overlap means overlapping interiors.** Two arrivals collide only when each starts before
   the other ends; arrivals that only touch, one ending in the millisecond the next starts, do
   not. A burst that starts arriving in the same millisecond another ends may not yet have been
   handed to the channel when the first is decided, since actions at one time run in the order
   they were scheduled; with interiors only, every burst that can collide with an arrival was
   sent strictly before it ended, so decision 0097 point 7 holds exactly. Deafness keeps its
   rule, edges included (decision 0021).
2. **A transmission does not collide with itself.** A burst and its duplicate copy (decision
   0020) come from the same transmission and never destroy each other; arrivals are told apart
   by their sender and send time.
3. **Reception.** `Channel.reception(delivery)` decides, once the arrival has ended, whether the
   receiver heard it, was deaf to it, or lost it in a collision, with the senders of the arrivals
   it overlapped. *Corrected in 0099: the senders it lost to, those whose overlapping arrivals
   it did not beat by the capture margin; the field is `Reception.lost_to`.* `PathModel.audible` declares a path not audible; `Channel.capture_margin_db` is
   the capture margin, 6 dB by default. The channel keeps every transmission and arrival
   until `forget_before` drops them, and the runner does not call it yet, so a run's checks
   grow with its length; the long many-station runs of T6.6 call it with a bound taken from
   the longest burst and path delay.
4. **What the receiver reports.** A collided burst is sensed but not decoded: the simulated
   adapter's busy detector counts it while it arrives, it reports one `RxFailure` without a mode
   per burst, and it writes a `collided` record per frame with `from` and `with`. A replay gives
   the station nothing for it.
5. **Keyed draws.** Each burst's effects come from a generator seeded with the seed, the path and
   the send time, and each path's fading timeline from a generator seeded with the seed and the
   path, starting at time 0 in its stationary distribution. A second burst on a path at the same
   send time is refused.
6. **S09 with collisions.** S09 has two initiators call one responder at the same moment, so
   their bursts now collide at it. A DISCONNECT lost in a collision leaves the responder holding
   the session until its silence timeout (spec 8.2, 15 minutes in simulation), which is the
   specified behaviour, while the scenario's rounds are 2 minutes apart. Its checks become: in
   every round each initiator holds at most one session with the responder, and the responder's
   halves are unique among all its open sessions; once settled, every session open at the
   responder is one its initiator holds. With the defect of decision 0046 point 3 put back,
   S09 fails on seed 1338 and on seeds 1 to 3 ("holds 2 sessions"), so the checks still catch
   it. Every invariant of spec 14.3 held on the failing seeds before the change.
7. **Evidence.** On the new channel, at the nightly counts: every session scenario, S01 to S10,
   over 2,000 seeds; the record scenario over 2,000; the two-gateway scenario over 200; 0
   problems each.
