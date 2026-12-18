<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0101 The QSY state machines

- Task: T6.4
- Status: accepted
- Wire impact: none

## Context

QSY moves an established session to a working frequency (spec 12). The session machine already
hands the initiator's session over in `Phase.QSY` and takes it back with `QsyEnded`; nothing on the
responder side exists yet. The simulator has frequencies and retuning (decision 0099), and
decision 0100 settled which candidates a station may use. This note fixes the lifecycle of a QSY
transaction on both sides before it is built: the states of spec 12.6, the events that are not
timers (a COMMIT on the air, a retune completed), the failure paths, duplicates, and what the
runtime sends while a transaction runs. The lifecycle is repeated in the docstring of
`state/qsy.py`, and every row has a test.

## Decisions

1. **Two pure machines.** `state/qsy.py` holds an initiator machine and a responder machine, one
   per session and transaction, built like the other machines: `step(state, event, now_ms)`
   returns the next state and the actions. The session machine is in `Phase.QSY` on both sides
   while a transaction runs, stops its keepalive and silence timers, and hands every frame and
   duplicate of the session to the QSY machine; the QSY machine owns the transaction's timers.
2. **When QSY is offered.** A station sets capability bit 0 (spec 5.6) only when QSY is enabled in
   its configuration and its adapter's declared timing uncertainties are each at most half the
   relative timing bound (spec 3.6): TX at most bound / 2 and RX at most bound / 2. Relative
   uncertainty is the sum of both stations' bounds, so two stations that each meet this are within
   it together, and each decides on its own declaration (Q05). Only simulated stations can enable
   QSY: a real gateway refuses the setting until the M8 review clears automatic frequency changes
   (spec 12, 13.5). A station that offers QSY but has no reachable ranges proposes none and rejects
   with reason 3 (decision 0100).

### Initiator

| State | Event | Action | Next |
| --- | --- | --- | --- |
| CONNECTED | Operator asks to move, with candidates | Keep the candidates that pass its own checks (point 8); none left: notify, stay. Otherwise stop starting new records and wait up to the quiesce limit for outstanding acknowledgements | QUIESCING |
| QUIESCING | Acknowledgements in, or the quiesce limit | Session to `Phase.QSY`; send QSY_PROPOSE with the next nonzero transition ID (serial arithmetic) | PROPOSED |
| PROPOSED | QSY_ACCEPT, same ID, index of a proposed candidate | Send QSY_COMMIT | COMMIT_SENT |
| PROPOSED | QSY_REJECT, same ID | Notify the reason; `QsyEnded(connected)` | CONNECTED |
| PROPOSED | No answer after the proposal retries | Notify; `QsyEnded(connected)` | CONNECTED |
| COMMIT_SENT | The first COMMIT that reaches TX completion | Fix the transition instant: that completion plus the delay | COMMIT_SENT |
| COMMIT_SENT | QSY_COMMIT_ACK, the instant fixed | Stop repeating COMMIT | WAIT |
| COMMIT_SENT | Response wait over, tries left | Repeat COMMIT, carrying the delay remaining to the instant once it is fixed | COMMIT_SENT |
| COMMIT_SENT | Tries exhausted, the instant fixed | Keep the schedule (spec 12.3 transition policy) | WAIT |
| COMMIT_SENT | Tries exhausted, no COMMIT reached TX completion | No move: notify; `QsyEnded(connected)` | CONNECTED |
| WAIT | The transition instant | `Retune(candidate)` | RETUNING |
| RETUNING | `RetuneDone(ok)` | Send LINK_PROBE carrying the transition ID, again at each rendezvous interval | RENDEZVOUS |
| RETUNING | `RetuneDone(failed)` | `Retune(discovery)` | RETURNING |
| RENDEZVOUS | LINK_PROBE_REPLY with the transition ID | `QsyEnded(connected)` on the new frequency | CONNECTED |
| RENDEZVOUS | The confirmation window ends | `Retune(discovery)` | RETURNING |
| RETURNING | `RetuneDone(ok)` | Send RESUME, cause 1, with the transition ID; `QsyEnded(recovery)` | LINK_RECOVERY |
| RETURNING | `RetuneDone(failed)` | Inhibit all transmission (point 7); notify the operator; `QsyEnded(stranded)` | LINK_RECOVERY |

### Responder

| State | Event | Action | Next |
| --- | --- | --- | --- |
| CONNECTED | QSY_PROPOSE, new transition ID | Evaluate (point 8); reject: send QSY_REJECT, cache it, remember the ID | CONNECTED |
| CONNECTED | QSY_PROPOSE, new transition ID | Evaluate; accept: session to `Phase.QSY`, send QSY_ACCEPT, cache it, remember the ID | ACCEPTED |
| ACCEPTED | TX completion of the first ACCEPT | Start the accepted wait (point 6) | ACCEPTED |
| ACCEPTED | QSY_COMMIT, same ID and index | Fix the instant: this COMMIT's RX completion plus its remaining delay; send QSY_COMMIT_ACK | WAIT |
| ACCEPTED | The accepted wait ends | Keep the ID; `QsyEnded(connected)` | CONNECTED |
| WAIT | QSY_COMMIT, same ID (a repeat) | Send QSY_COMMIT_ACK; compare its implied instant with the fixed one within the relative bound, note a difference, never move the instant | WAIT |
| WAIT | The transition instant | `Retune(candidate)` | RETUNING |
| RETUNING | `RetuneDone(ok)` | Listen | RENDEZVOUS |
| RETUNING | `RetuneDone(failed)` | `Retune(discovery)` | RETURNING |
| RENDEZVOUS | LINK_PROBE with the transition ID | Send LINK_PROBE_REPLY | RENDEZVOUS |
| RENDEZVOUS | Another valid initiator frame after a reply | `QsyEnded(connected)` on the new frequency | CONNECTED |
| RENDEZVOUS | The confirmation window ends | `Retune(discovery)` | RETURNING |
| RETURNING | `RetuneDone(ok)` | Listen; `QsyEnded(recovery)`, passive | LINK_RECOVERY |
| RETURNING | `RetuneDone(failed)` | Inhibit all transmission (point 7); notify the operator; `QsyEnded(stranded)` | LINK_RECOVERY |
| CONNECTED or LINK_RECOVERY | RESUME, cause 1, transition ID of the transaction it saw in QSY_PROPOSE | As spec 8.3, whether or not it received COMMIT (Q03) | CONNECTED |

3. **Retries.** A retry count is the number of attempts after the first, so a count of r means
   r + 1 sends at most. The initiator repeats an unanswered PROPOSE after the response wait, up to
   the proposal retries (simulation default 3), each a new frame with the same transition ID and
   candidates, and gives up after the last wait (table above); COMMIT has its own retries
   (simulation default 3) under the same rule.
4. **Failed sends are not moves.** A COMMIT whose job fails or is cancelled before TX completion
   fixes nothing and counts as one try. Only the first COMMIT that reaches TX completion fixes the
   transition instant; later COMMITs carry the delay remaining to that instant. If no COMMIT reaches
   TX completion within the tries, there is no move. Once one has, the initiator moves on schedule
   with or without COMMIT_ACK: one wasted move is preferred to one station stranded (spec 12.3).
5. **The responder's instant.** It is fixed by the first valid COMMIT the responder receives,
   anchored on that frame's RX completion on its own monotonic clock, and never moved after.
6. **The accepted wait.** The responder waits for COMMIT from the TX completion of its first
   ACCEPT, for (proposal retries + 1 + COMMIT retries + 1) x the response wait: long enough for an
   initiator that receives the ACCEPT only after its last PROPOSE to still send every COMMIT. A
   repeated PROPOSE does not restart it. A COMMIT arriving after the wait has ended is ignored; if
   the initiator moves alone, the rendezvous fails and both meet again through RESUME cause 1
   (spec 12.5).
7. **Retuning reports its outcome.** `Retune(dial_hz)` is an action; the runtime answers it with
   `RetuneDone(ok)` once the radio is on the frequency and settled, or `RetuneDone(failed)`.
   Nothing is sent on the new frequency until `RetuneDone(ok)`: a requested retune is not a
   completed one. A failed retune to the candidate returns to the discovery frequency, as a
   rendezvous that failed. A failed return leaves the station on a frequency nobody agreed to: the
   runtime stops all transmission from the station, notifies the operator, and does not retry on
   its own; the operator retunes it, and the sessions end through their liveness rules meanwhile.
8. **Candidate checks, in one order on both sides.** Each candidate is checked, in the order the
   initiator listed them, until its first failure: reachable without a tuning carrier (decision
   0100), else reason 3; permitted by the band plan, the operator's permission and the cross-band
   rule (spec 12.1), else reason 1; not known to be occupied, else reason 2. Occupancy comes only
   from the station's own recent observations of that frequency; with none it is unknown, which is
   not occupied, and the transmit controller's listen-before-transmit still applies on the new
   frequency (spec 13.3). The initiator proposes only candidates that pass all three for itself.
   The responder first checks for an operator decision where one is required (declined: reason 4),
   then selects the first candidate that passes all three for itself. When none does, it rejects
   with the reason every candidate failed with if they all failed with the same one, and otherwise
   with reason 0 (no suitable candidate). Checking reachability first keeps decision 0100: a station
   with nothing reachable always answers reason 3.
9. **Duplicates and conflicts (spec 12.4).** A transport retry is a new frame with a new sequence
   number and goes through these rules; a link-level repeat with the same sequence number arrives as
   a duplicate (decision 0076) and goes through them too, without restarting any timer or window.
   Same transition ID and candidates: the cached ACCEPT or REJECT again. Same ID, other candidates:
   QSY_REJECT reason 5. An older ID: discarded. A new ID while a transaction is active (ACCEPTED,
   WAIT, RETUNING, RENDEZVOUS, RETURNING): QSY_REJECT reason 6. A repeated COMMIT: the row in WAIT.
10. **What is sent during `Phase.QSY`.** The runtime holds a session's own frames while it
    recovers (decision 0071), and RESUME passes only because it is a discovery-envelope frame. QSY
    frames are session-envelope frames (spec 12.2), so `Phase.QSY` is not a held phase like
    LINK_RECOVERY: in it the QSY frames (0x40 to 0x44), LINK_PROBE and LINK_PROBE_REPLY carrying the
    transition ID, and DISCONNECT and DISCONNECT_ACK go out, and every other frame of the session
    waits, kept. The initiator
    quiesces before the phase changes, so its outstanding records can still be acknowledged; the
    responder enters the phase when it accepts.
11. **Hand-offs.** Both machines end with `QsyEnded`: connected (on the new frequency after a
    rendezvous, or on the old one when there was no move), recovery (back on the discovery frequency
    after a failed rendezvous: the initiator sends RESUME cause 1, the responder waits passively,
    spec 8.3, 12.5), or stranded (point 7). On connected, the session machine restarts its keepalive
    and silence timers. After a failed QSY there is no automatic second attempt (spec 12.5).
12. **Timing values, simulation defaults.** The delay is the smallest that spec 12.3 allows for the
    COMMIT retries (3), with a retune and settle margin of 2 s that covers both stations' settle
    times, rounded up to 100 ms. The rendezvous interval is the response wait (15 s), and the
    confirmation window is four rendezvous intervals plus twice the relative timing bound (64 s).
    The quiesce limit is the response wait. These are simulation values, recalibrated after RF
    trials like the other timers (decision 0031). Q04 and Q05, the timing tests, are T6.5.
13. **Stale events.** `Retune`, `RetuneDone`, the TX completions the machines wait for and their
    timers carry the transition ID. An event for any other ID is ignored, so a late completion
    never advances a newer transaction; a late ACCEPT, COMMIT_ACK or LINK_PROBE_REPLY for a
    finished transaction is ignored too and reopens nothing.
14. **Transition IDs.** 16-bit, compared with serial arithmetic. The initiator counts up per
    session from 1, skipping 0. The responder keeps the last ID it saw and its cached answer for
    the session's life, for duplicates (point 9) and for RESUME cause 1.
15. **A frame and a timeout at the same instant.** The simulator runs same-time actions in a
    fixed order (decision 0021), so a run reproduces. Either order is safe: a probe reply arriving
    as the confirmation window ends either completes the rendezvous or sends both stations back
    through RESUME cause 1. Tests cover both orders. RESUME is sent on the discovery frequency, so
    a responder still at its rendezvous does not hear it; it meets it after its own window has
    ended and it has returned. That is safe because the initiator's recovery outlasts the
    responder's stay: both use the same confirmation window, and the responder's instant is within
    the relative timing bound of the initiator's, so the responder is back at most the bound plus
    its settle time after the initiator has begun recovering. The initiator's RESUME attempts span
    the recovery budget (180 s in simulation), far longer than the bound and the settle margin
    (2 s each). This assumes both stations meet the timing condition under which they offered QSY
    (point 2). After a successful
    rendezvous the initiator's first frame is a LINK_PROBE with POLL, at once; if the responder
    has already returned, the initiator's recovery on the working frequency fails, the session
    closes, and both are back on the discovery frequency within the recovery budget (point 19).
16. **One radio, one moving session.** A QSY moves the station's radio. A station proposes QSY
    only when the session is its only one, and as responder rejects with reason 3 when it has
    another. While any session is in `Phase.QSY`, or the station is off the discovery frequency,
    it opens and accepts no other session; a session request it hears off the discovery frequency
    is ignored, since answering it would be a discovery frame there (point 19).
17. **Silence while retuning.** While a retune is pending or settling, and once stranded
    (point 7), the runtime sends nothing from the station, not only from the session. The
    simulator refuses a transmission during settling (decision 0099), so a fault here fails a test.
18. **Closing during QSY.** A local disconnect before any COMMIT has reached TX completion (or,
    at the responder, before a COMMIT has fixed its instant) ends the transaction and disconnects
    on the current frequency. After that the move is committed (point 4): the disconnect waits
    until the transaction ends, then goes out on the working frequency after a successful
    rendezvous, or through the recovery path after a failed one, so the two stations are never
    left on different frequencies by it. A DISCONNECT received during `Phase.QSY` is answered with
    DISCONNECT_ACK and ends the transaction at once, without a move: a station sends DISCONNECT
    only before it is committed, so the peer that sent it stays on the current frequency. This
    holds even for an initiator whose COMMIT is already on the air: the responder disconnected
    before that COMMIT fixed anything, and a COMMIT for its closed session is ignored. The
    initiator decides when the operator disconnects: if no COMMIT completion has reached it by
    then, it cancels and sends DISCONNECT, and a completion reported later, for a COMMIT that was
    already on the air, is stale (point 13) and moves nothing. A responder that fixed its instant
    from that COMMIT then receives the DISCONNECT and stays too, so both remain on the current
    frequency. Deferring a received DISCONNECT instead would move that responder alone. Pending
    timers and actions are cancelled, and frames of a closed session are dropped. A
    restarted station starts on the discovery frequency.
19. **Back to the discovery frequency.** When the moved session closes, for any reason, including
    a recovery that ends without it, the station retunes to the discovery frequency and sends
    nothing until it has settled there. Recovery itself stays on the working frequency (spec 8.3):
    a station that retuned on its own while its peer still tried to recover there could strand
    them both. While off the discovery frequency the station sends no beacons or other
    discovery frames. Spec 12 does not say what a station does after a moved session ends;
    points 16 and 19 go to the specification revision at the end of M6.
