<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0027 Keepalive, silence detection and recovery

- Task: T3.4
- Status: accepted
- Wire impact: none

## Decisions

1. **In the session machines.** Keepalive and silence detection need the
   session's own frames and phases, so they are part of `Initiator` and
   `Responder`, not a separate machine. `LinkLost` stays as an event for any
   other detector, and the runtime reports the session frames it sends with
   `FrameSent` and anti-replay duplicates with `DuplicateReceived`.
2. **Initiator idle time.** The keepalive timer restarts on every frame sent or
   received on the session, so a LINK_PROBE goes out after a keepalive interval
   without a frame in either direction (spec 8.2).
3. **Unanswered probes.** After a probe the initiator waits 6 s for any valid
   frame from the responder (the Pyrsos-SIM initial ACK timeout), then probes
   again; the third unanswered probe makes the link lost (spec 8.2). Any valid
   responder frame answers the probes. On an idle link this detects a loss
   within one keepalive interval plus about 18 s.
4. **Silence under traffic.** While the record machines report records awaiting
   an answer (`RecordsOutstanding`), the initiator also declares the link lost
   after 120 s without a valid responder frame, the shorter silence of spec 8.2
   (a simulation default until link profiles give their own value).
5. **Responder silence.** The responder declares the link lost after the silence
   timeout without a valid initiator frame: three keepalive intervals, or 120 s
   while it has records awaiting an answer.
6. **Probe replies.** The responder answers every LINK_PROBE with a
   LINK_PROBE_REPLY carrying the same probe and transition IDs, no UTC, unknown
   SNR and its receive credit, and keeps the last reply for a duplicate probe
   (spec 9.3). A probe in ACCEPTED or LINK_RECOVERY is also answered, as it
   connects or resumes the session.
7. **Unknown sessions.** `UnknownResume` answers, at station level, a RESUME
   addressed to this station for a Session ID it does not hold with RESUME_ACK
   status 1, at most once per source per 10 s (spec 9.2), so a restarted
   responder ends the initiator's recovery at once (L03).
8. **One-sided loss.** A responder that alone thinks the link is lost returns
   to CONNECTED on the next initiator frame if it arrives before the passive
   deadline; an initiator that alone thinks so is answered RESUME_ACK status 0
   by the connected responder (L05). Neither starts a new session.
