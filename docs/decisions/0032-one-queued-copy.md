<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0032 One queued copy of a repeated frame

- Task: with T4.1
- Status: accepted
- Wire impact: none

## Decisions

1. **Rule.** When a machine repeats a frame while an identical one (same type,
   envelope and body; only the sequence number would differ) is still waiting
   in the station's transmit queue, the runtime does not queue it again. One
   copy waits, however long channel access or the duty cycle holds it, and it
   takes its sequence number only when queued.
2. **Why.** Machines start their response timers when they emit a frame. Under
   a long hold a retry could otherwise pile up behind its first copy and send
   both. Response waits measured from the moment a frame is on the air
   (`FrameSent`, decision 0030) are the model for the record ACK timer (T4.1).
3. **Scope.** The rule covers every frame: SESSION_REQUEST, DISCONNECT and
   channel retries, cached replies to duplicates, and record retransmissions.
