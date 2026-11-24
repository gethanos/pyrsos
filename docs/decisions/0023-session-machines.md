<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0023 Session initiator and responder machines

- Task: T3.1
- Status: accepted
- Wire impact: none

## Decisions

1. **Two machines, one state type.** `Initiator` and `Responder` implement the
   tables of spec 9.1 and 9.2 over a shared `SessionState` with a `Phase`. Every
   row has a named test (`test_9_1_rowNN`, `test_9_2_rowNN`), plus the
   session-setup duplicates of 9.3.
2. **Sequence numbers.** The machines build frames with sequence 0. The runtime
   numbers each new frame from its sequence space as it sends it (spec 4.4),
   so a retried SESSION_REQUEST is a new frame with the same Request ID.
3. **Randomness.** Request IDs and Session ID halves arrive in `Connect` and
   `AcceptRequest`. Backoff timers are a new action, `StartBackoff`: the runtime
   adds a random delay from 0 to its jitter, drawn from the seed. `Notify` is a
   new action for what the operator or application must learn.
4. **Waits the spec leaves open.** A request is retried after a response wait
   (6 s, the Pyrsos-SIM initial ACK timeout of A.4) plus the 6.2 backoff with
   full jitter (3 s doubling, capped at 60 s), up to 4 retries. RESUME is
   repeated after a jittered delay from 10 s doubling to 60 s, within 8
   attempts and 180 s. DISCONNECT is repeated every 6 s, up to 3 times.
5. **Glare.** In REQUEST_SENT, a SESSION_REQUEST from the same peer is discarded
   by the lower station; the higher one closes its attempt and emits
   `BecomeResponder` with the incoming request, which the runtime hands to a new
   responder that auto-accepts it (spec 6.7).
6. **Other machines decide, the session reacts.** Silence detection (T3.4)
   sends `LinkLost`; the QSY machine (M6) takes the session in the `QSY` phase
   and returns `QsyEnded`. A valid session frame that carries more than session
   control is passed on with `Delivered`.
7. **Checks the machine keeps.** Even after validation steps 1 to 8, the machines
   act only on frames from their peer and their request or session, with the
   peer's DIR, and on a DISCONNECT only when its callsign is the stored peer
   (L06). An invalid SESSION_ACCEPT closes the attempt locally and sends
   nothing (spec 6.4).
8. **After closing.** A responder that rejected keeps the REJECT for the request
   cache time and resends it on a duplicate request; a closed session still
   acknowledges a duplicate DISCONNECT (spec 9.3).
9. **Left to later tasks:** RESUME for an unknown session (station level, T3.4),
   keepalive measured on actual traffic and silence detection (T3.4),
   CALLSIGN_ID and ERROR (T3.5).
