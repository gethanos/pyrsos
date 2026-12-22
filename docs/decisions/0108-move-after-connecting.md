<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0108 The many-station scenario moves a session after it connects

- Task: T6.7
- Status: accepted
- Wire impact: none

## Context

The scenario of decision 0105 asked each initiator to move its session 90 s after its call.
A pair that was not connected by then got no move for the rest of the run. With twelve
stations calling within 30 s, many pairs connect later than that: over 2,000 seeds the
scenario started 3.07 QSY transactions per run for its six pairs. The comparison of decision
0106 point 3 therefore measured, in part, how often the scenario asked for a move, not only
what QSY does once a session has the chance to move.

## Decisions

1. **The move follows the connection.** With QSY, a pair's session is asked to move 90 s after
   the scenario first sees the pair connected, whenever that is. A pair that never connects is
   never asked, and no move is asked for once the sessions are closed. A pair is asked once
   per run. The scenario checks on every run that each move fell due at that time.
2. **The other draws stay as they were.** Paths, calls, waits before calling again and records
   are drawn from the scenario's own stream before the run, as in decision 0105 point 3, so
   the runs with and without QSY still share them. The time of the move now follows what the
   protocol did, as the redials and the outbox already do.
3. **Both measurements are kept.** The T6.7 report gives the results of the scenario as 0105
   defined it, on the commit those runs used, and the results with this correction, each
   labelled. The correction answers a different question: how much QSY helps when every
   connected session gets the chance to move. It is not assumed to give better results.
4. **The criteria do not move.** Decision 0106 applies unchanged to both.
