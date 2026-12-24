<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0031 Session scenarios and the M3 gate

- Task: T3.7
- Status: accepted
- Wire impact: none

## Context

Spec 15.2 closes M3 when the S, H and L tests, A05 and A06, and invariants 1,
2 and 5 to 7 pass in the simulator. Running S01 to S10 with full station
runtimes over many seeds exposed four behaviours that only show when the
machines run together on a shared channel; each is fixed here.

## Decisions

1. **Scenarios.** `tests/scenarios.py` runs each scenario with two or three
   station runtimes on the simulator. The seed chooses the channel's delay and
   jitter and every random value the stations draw. Every run also checks
   invariants 1, 2, 5, 6 and 7: every session settles in CONNECTED or CLOSED;
   no sequence number is reused for different bytes; requests and DISCONNECT
   are bounded and pending timers stay finite; a frame with an unknown Session
   ID or this station's own DIR changes no state; no radio is left keyed, and a
   closed session sends nothing but the answer to its DISCONNECT and the final
   CALLSIGN_ID.
2. **Channel access is wired.** The adapter's busy detector already exists as the
   `busy` and `ready` health events of spec 3.5 item 6. The simulated adapter
   reports `busy` while at least one burst arrives at it and `ready` when the
   last one ends; a burst the channel lost, such as one on a path the station
   cannot hear, is never sensed. The runtime feeds these to the channel-access
   machine and sends each burst only when access reports the channel clear. A
   frame whose channel stayed busy for the maximum deferral is dropped and
   reported; its machine's own retry sends it again. Without this, glare with
   colliding requests (S07) failed on about 2 % of seeds.
3. **The first session frame waits for its reply.** The initiator's first frame
   polls (spec 6.6); it now counts as an unanswered probe and is repeated after
   the response wait until a reply comes, instead of after a keepalive
   interval. Otherwise a lost first frame left the responder in ACCEPTED until
   its idle limit closed it (S03).
4. **Response wait.** Control frames are repeated after 15 s, not 6 s: a short
   burst each way in the robust mode, channel access at both ends, turnaround
   and delay. This applies to SESSION_REQUEST retries, probe replies, DISCONNECT
   and CHANNEL_OPEN or CLOSE. With 6 s, channel access made answers arrive after
   the retry and caused needless repeats (S01).
5. **A closed session's queue is emptied.** When a session closes, its frames
   still waiting for the channel are dropped, except a DISCONNECT_ACK; the
   final CALLSIGN_ID is queued after that (invariant 7).
6. **Busy stations and Session ID halves.** A station with `max_sessions`
   sessions open (4 by default) answers a further request with SESSION_REJECT
   reason 1 (S08). Halves are random, nonzero, distinct from open sessions in the
   same role, and not reused with the same peer within the 24 h stale-frame
   horizon (spec 4.2, S09).
7. **Beyond the catalogue.** Under repeated fades every recovery ends within its
   budget plus the last backoff, and a new recovery starts only after the peer
   was heard again. Stations that hear each other overlap their transmissions
   less than stations hidden from each other: channel access reduces collisions
   and prevents none. Two stations closing at the same moment keep every safety
   rule.
8. **Budgets.** CI runs 20 seeds per scenario (PYRSOS_SCENARIO_SEEDS); the
   nightly job runs 2,000. `enforced_milestone` is now M3: 37 catalogue IDs
   are required on every pull request.
9. **For the next specification revision.** Spec 3.5 should say that the `busy`
   health event is the adapter's channel assessment, stamped like every adapter
   event, that a station without one runs the listen period and backoff alone
   and says so in its capabilities, and that unknown is never clear.

## M3 gate run

Run on 2026-11-26, Python 3.13, seeds 1 to 2,000 for every scenario, each run
with its invariant checks:

| Scenario | Seeds | Problems |
| --- | --- | --- |
| S01 Normal setup | 2,000 | 0 |
| S02 Lost ACCEPT | 2,000 | 0 |
| S03 Lost first initiator frame | 2,000 | 0 |
| S04 No common link profile | 2,000 | 0 |
| S05 ACCEPT selecting an unoffered profile | 2,000 | 0 |
| S06 Glare, both heard | 2,000 | 0 |
| S07 Glare, collision | 2,000 | 0 |
| S08 Busy station | 2,000 | 0 |
| S09 Session ID halves | 2,000 | 0 |
| S10 Channels partly accepted | 2,000 | 0 |

With H01, H02, L01 to L07, A05 and A06 passing, the M3 gate of spec 15.2 is met.

*Corrected in 0126: the SESSION_REJECT of a refused request also stays in the queue when the attempt closes (point 5).*
