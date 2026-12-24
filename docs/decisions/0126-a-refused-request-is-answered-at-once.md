<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0126 A refused request is answered at once

- Task: before T7.7
- Status: accepted
- Wire impact: none

## The defect

A station that refuses a SESSION\_REQUEST answers with SESSION\_REJECT and closes its side of the attempt. Closing
takes the frames of a session out of the transmit queue (0031), and the SESSION\_REJECT went with them. Only
the caller's second request, 15 s or more later, was answered, from the cache of spec 6.7. It was so
for every refusal: a busy station, no common link profile, and an operator who declines.

## Decision

The SESSION\_REJECT stays in the queue when the attempt closes, as the DISCONNECT\_ACK does. Invariant 7 (spec
14.3) is about the data of a session, and a refused request never became one. A repeated request is
answered from the cache, as before.

## Measured

Five calls that the operator declines, on Pyrsos-SIM: before, the caller learned of it 20.6 to 24.0 s after its
call, after two requests. Now the first request is answered.
