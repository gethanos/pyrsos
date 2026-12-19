# SPDX-License-Identifier: AGPL-3.0-or-later
"""QSY initiator and responder machines (spec 12; T6.4; decisions 0101, 0102).

Both are pure (Guide 6.3): ``step(state, event, now_ms)`` returns the next
state and the actions. One runs per session and transaction while the session
machine is in ``Phase.QSY``; it owns the transaction's timers, and the
session's keepalive and silence timers are stopped meanwhile.

Lifecycle of the initiator
--------------------------

CONNECTED, the operator asks to move: keep the candidates that pass its own
checks (below); none: notify and stay. Otherwise stop starting new records and
wait, at most the quiesce limit, for outstanding acknowledgements: QUIESCING.

QUIESCING, acknowledged or the limit reached: the session enters ``Phase.QSY``;
send QSY_PROPOSE with the next nonzero transition ID: PROPOSED.

PROPOSED: QSY_ACCEPT with the same ID and the index of a proposed candidate
sends QSY_COMMIT: COMMIT_SENT. QSY_REJECT with the same ID, or no answer after
the proposal retries (one PROPOSE per response wait, each a new frame with the
same ID and candidates), notifies and ends connected, with no move. A retry
count is the attempts after the first: r retries mean r + 1 sends at most.
Every response wait starts when the frame's job ends, on the air or not, so
no frame of the transaction is in flight when a wait ends (decision 0102).

COMMIT_SENT: the first COMMIT that reaches TX completion fixes the transition
instant, that completion plus the delay. A COMMIT that fails or is cancelled
before TX completion fixes nothing and counts as a try. Each response wait
without COMMIT_ACK repeats COMMIT, carrying the delay remaining to the fixed
instant. COMMIT_ACK, or the tries exhausted, with the instant fixed: WAIT.
Tries exhausted and no COMMIT ever reached TX completion: no move; notify and
end connected. The instant reached while still repeating: stop repeating and
``Retune(candidate)``: RETUNING. The delay covers the repeats: COMMIT retries
times the response wait, plus one COMMIT airtime and the retune margin.

WAIT, the instant: ``Retune(candidate)``: RETUNING. ``RetuneDone(ok)``: send
LINK_PROBE carrying the transition ID, again at each rendezvous interval:
RENDEZVOUS. ``RetuneDone(failed)``: ``Retune(discovery)``: RETURNING. Nothing
is sent on the new frequency before ``RetuneDone(ok)``.

RENDEZVOUS: LINK_PROBE_REPLY with the ID ends connected on the new frequency;
the first frame after it is a LINK_PROBE with POLL, at once. The confirmation
window ending: ``Retune(discovery)``: RETURNING.

RETURNING: ``RetuneDone(ok)`` sends RESUME, cause 1, with the ID, and ends in
recovery. ``RetuneDone(failed)`` ends stranded: the runtime stops all
transmission and notifies the operator, who retunes the station.

Lifecycle of the responder
--------------------------

CONNECTED, QSY_PROPOSE with a new ID: evaluate (below) and remember the ID for
a later RESUME. Reject: send and cache QSY_REJECT, stay. Accept: the session
enters ``Phase.QSY``; send and cache QSY_ACCEPT: ACCEPTED.

ACCEPTED: the accepted wait runs from the end of the first ACCEPT's job, sent
or not, for (proposal retries + 1 + COMMIT retries + 1) x the response wait; a
repeated PROPOSE does not restart it, and a COMMIT after it has ended is ignored (a lone
move by the initiator meets the responder again through RESUME cause 1).
QSY_COMMIT with the same ID and index fixes the instant, its RX completion plus
its remaining delay, and sends QSY_COMMIT_ACK: WAIT. The wait ending ends
connected, with no move; the ID is kept.

WAIT: a repeated COMMIT is answered with COMMIT_ACK; its implied instant is
compared with the fixed one within the relative timing bound, a difference is
noted, and the instant never moves. The instant: ``Retune(candidate)``:
RETUNING. ``RetuneDone(ok)``: listen: RENDEZVOUS. ``RetuneDone(failed)``:
``Retune(discovery)``: RETURNING.

RENDEZVOUS: each LINK_PROBE with the ID gets LINK_PROBE_REPLY; the next valid
initiator frame after a reply ends connected on the new frequency. The
confirmation window ending: ``Retune(discovery)``: RETURNING.

RETURNING: ``RetuneDone(ok)`` ends in passive recovery; ``RetuneDone(failed)``
ends stranded, as for the initiator. In CONNECTED or LINK_RECOVERY, a RESUME
with cause 1 and the ID of the transaction it saw in QSY_PROPOSE is accepted
whether or not COMMIT arrived (spec 12.5; Q03). RESUME comes on the discovery
frequency, so a responder meets it only after returning, which is at most the
relative timing bound plus its settle time after the initiator began
recovering; the recovery budget outlasts that.

Candidate checks
----------------

In the initiator's order, each candidate until its first failure: reachable
without a tuning carrier (decision 0100), else reason 3; permitted by the band
plan, the operator's permission and the cross-band rule (spec 12.1), else
reason 1. The initiator proposes only candidates that pass both for itself; the
responder selects the first that passes both for itself, and if none does,
rejects with the reason all candidates failed with when it is the same, else
reason 0. Occupancy (reason 2) and an operator's decision (reason 4) wait for
station observations and an interface for them; until then nothing counts as
occupied and a station accepts by these checks alone.

Duplicates and conflicts (spec 12.4)
------------------------------------

Transport retries (new frames) and link-level duplicates (the same sequence
number) both go through these rules, and neither restarts a timer or window:
the same ID and candidates get the cached answer again; the same ID with other
candidates gets QSY_REJECT reason 5; an older ID is discarded; a new ID while a
transaction is active (ACCEPTED, WAIT, RETUNING, RENDEZVOUS, RETURNING) gets
QSY_REJECT reason 6.

What is sent
------------

During ``Phase.QSY`` the runtime sends the QSY frames (0x40 to 0x44),
LINK_PROBE and LINK_PROBE_REPLY carrying the transition ID, and DISCONNECT_ACK;
every other frame of the session waits, kept, and DISCONNECT is never sent.
Both machines end with ``QsyEnded``: connected, recovery or stranded. After a
failed QSY there is no automatic second attempt.

Station rules (decision 0101 points 13 to 19)
---------------------------------------------

Events, timers and actions carry the transition ID; any other ID is ignored, so
nothing late advances a newer transaction or reopens a finished one. IDs are
16-bit, serial arithmetic, counted from 1 per session, skipping 0; the
responder keeps the last ID and its cached answer for the session's life.

A QSY moves the radio: only a station's single session moves; a responder with
another session rejects with reason 3; while a session is in ``Phase.QSY`` or
the station is off the discovery frequency, no other session opens, and a
request heard off the discovery frequency is ignored. Nothing at all is sent
from the station while a retune is pending or settling, or once stranded.

A station never sends DISCONNECT in ``Phase.QSY``: a local disconnect waits
until the transaction ends (during quiescing, before PROPOSE, it ends the
transaction and disconnects as usual). A received DISCONNECT closes the session
at once, with DISCONNECT_ACK and no move: its sender was not in ``Phase.QSY``,
so it had not accepted or proposed, and no COMMIT exists. A station that has
sent DISCONNECT is DISCONNECTING and never evaluates a PROPOSE, so it cannot
accept one. When the moved session closes, for any reason, the station retunes
to the discovery frequency and is silent until settled; recovery itself stays
on the working frequency. Off the discovery frequency the station sends no
discovery frames."""
