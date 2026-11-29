<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0073 What ends link recovery

- Task: after 0.1.0 (observed while testing 0071; reviewed with the external reviewer)
- Status: accepted
- Wire impact: none; specification revision 12 (8.3)

## Context

Spec 8.3 step 4 ended recovery on "any valid session frame from the responder". But 8.4 has a
closing station send a final CALLSIGN_ID in the session envelope after its session ended. Heard
first when the link returned, that frame resumed a session the peer had already closed, until
liveness noticed.

## Decisions

1. **CALLSIGN_ID never ends recovery,** on either side: it identifies a station and shows
   nothing about its session. RESUME_ACK and the peer's other session frames still do.
2. **A DISCONNECT heard during recovery is answered and closes the session,** before any rule
   of 8.3 applies (8.5). The previous code reached the same end by resuming first; the order is
   now explicit and tested on both sides.
3. **One predicate in the session machine,** `_shows_live_session`, says which frames count.
4. **Evidence.** A two-station test reproduces the case found in 0071: the peer closes while the
   link is down, its final CALLSIGN_ID is the first frame heard; the session never resumes and
   closes as soon as its RESUME is answered. It fails on the code before. A second test covers a
   DISCONNECT during recovery.
