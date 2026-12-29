<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0160 The call the operator sends himself

- Task: T7.24
- Status: accepted
- Wire impact: none

## Context

"Send anyway" (0130) did not always send. A beacon, or another call, that waited in front of the call was tried first, was refused because the
channel was busy, and was tried again every second, so the call was never reached. And a call whose 30 s on a busy channel (spec 6.2)
ran out just after the operator's word was dropped until its next try. The page said for a second that the call goes out, and then
that the channel is busy.

## Decisions

1. **The operator's call goes before whatever else waits,** for that one transmission. The rest keeps its order.
2. **Channel access starts over with his word,** so the call has its full time from there.
3. **The page says that the call goes out until it does.**

## Evidence

- Two tests in simulation, one for each, that fail on the code before.

## Limits

- What the modem or the radio refuses holds the call back as before: a pause, a blocked transmitter, the duty cycle.
- Not tried on a radio yet.
