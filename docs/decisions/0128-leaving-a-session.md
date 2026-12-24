<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0128 Leaving a session without a frame

- Task: with T7.8 (the operator's choice of a frequency, decision 0127)
- Status: accepted
- Wire impact: none

## Context

An operator who chooses another frequency while a session is open ends that session. DISCONNECT and its
repeats would go out on the new frequency, where the peer is not. So would the last identification of the
session, although the station sent nothing there.

## Decision

1. **`StationRuntime.leave(key)` ends a session at once, in every phase, and sends nothing for it.** Its frames that
   wait are withdrawn. A burst on the air is the transmit controller's and is not touched.
2. **Its records that were not confirmed are reported,** as when a link is lost.
3. **The peer finds out by its own timers,** as when a station disappears. A peer that is heard after all still
   gets its answer: DISCONNECT\_ACK for a DISCONNECT (spec 8.5), and status 1 for a RESUME (spec 8.3).
4. **The last identification is left out as well.** On the old frequency the station has identified itself at the
   setup and at the interval of spec 8.4; the last interval ends without one.
5. **`disconnect` stays the normal way to end a session.** `leave` is for a station that goes where the peer is not.
