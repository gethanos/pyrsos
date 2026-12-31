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
times a response wait and a COMMIT airtime, plus one COMMIT airtime and the
retune margin (decision 0103).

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
enters ``Phase.QSY``; send and cache QSY_ACCEPT: ACCEPTED. The operator has to
decide: the session enters ``Phase.QSY``, so that its records wait and spend no
retries, notify, and send nothing: ASKING.

ASKING (decision 0170): a repeated PROPOSE says that the initiator still waits, and
starts the ask wait again. The operator's answer is cached and goes out at once
while the initiator listens for it, which is the answer window after its last
PROPOSE; later than that it would meet the next PROPOSE, so it goes out when that
one has been heard. Accept: ACCEPTED. Decline: QSY_REJECT reason 4, connected. The
ask wait ending, or any other frame of the initiator, says that the initiator has
given up: notify and end connected, with no move, whether or not the operator has
answered. A PROPOSE of that transaction that comes later still gets QSY_REJECT
reason 4. A newer transaction is evaluated afresh.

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
reason 0. Occupancy (reason 2) waits for station observations; until then nothing
counts as occupied.

These checks say where a station goes by itself, and only when its operator lets it
(``Proposed.by_itself``). A station whose operator can be asked (``QsyConfig.asks``)
asks him about everything else, and goes wherever he says (decisions 0127, 0170).
Without one it rejects: with the reason of the checks, or with reason 4 when they
pass but it does not go by itself.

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

from __future__ import annotations

import enum
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType

from pyrsos.codec import (
    Frame,
    LinkProbe,
    LinkProbeReply,
    QsyAccept,
    QsyCandidate,
    QsyCommit,
    QsyCommitAck,
    QsyPropose,
    QsyReject,
    SessionHeader,
)
from pyrsos.codec.constants import QSY_MAX_CANDIDATES
from pyrsos.codec.frames import Body
from pyrsos.codec.registry import FrameType, QsyRejectReason
from pyrsos.state.interface import (
    Action,
    CancelTimer,
    Event,
    Notify,
    SendFrame,
    StartTimer,
    Step,
    TimerFired,
)
from pyrsos.state.session import (
    RESPONSE_WAIT_MS,
    DuplicateReceived,
    FrameNotSent,
    FrameReceived,
    FrameSent,
    QsyOutcome,
)

Range = tuple[int, int]  # Hz, both ends included

# ------------------------------------------------------------------- config


@dataclass(frozen=True, slots=True)
class QsyConfig:
    """One station's QSY settings (decisions 0100 to 0102). The timing values are
    simulation defaults, tuned in T6.5 and recalibrated after RF trials."""

    discovery_hz: int
    passband_hz: Range  # the link profile's widest mode, relative to the dial
    credit: int  # carried in LINK_PROBE_REPLY, as the session machine does
    reachable_hz: tuple[Range, ...] = ()  # decision 0100: empty accepts no proposal
    authorized: frozenset[int] = frozenset()  # channel profiles the operator permits
    # channel profile -> where it may occupy, absolute Hz (as the transmit controller)
    bands_hz: Mapping[int, tuple[Range, ...]] = field(default_factory=lambda: MappingProxyType({}))
    cross_band: bool = False
    asks: bool = False  # the operator decides about what the station does not do by itself
    response_wait_ms: int = RESPONSE_WAIT_MS
    proposal_retries: int = 3
    commit_retries: int = 3
    commit_airtime_ms: int = 2_500  # a robust burst, as the adapter declares it
    retune_margin_ms: int = 2_000
    rendezvous_interval_ms: int = RESPONSE_WAIT_MS
    relative_timing_bound_ms: int = 2_000
    quiesce_limit_ms: int = RESPONSE_WAIT_MS

    @property
    def delay_ms(self) -> int:
        """Decision 0102 point 3 with 0103: each repeat follows the previous one's
        job end by a response wait, so the repeats take a response wait and a COMMIT
        airtime each; then the last COMMIT and the margin; to 100 ms."""
        each = self.response_wait_ms + self.commit_airtime_ms
        raw = self.commit_retries * each + self.commit_airtime_ms + self.retune_margin_ms
        return -(-raw // 100) * 100

    @property
    def confirmation_window_ms(self) -> int:
        """Decision 0101 point 12: four rendezvous intervals plus twice the bound."""
        return 4 * self.rendezvous_interval_ms + 2 * self.relative_timing_bound_ms

    @property
    def accepted_wait_ms(self) -> int:
        """Decision 0101 point 6."""
        sends = self.proposal_retries + 1 + self.commit_retries + 1
        return sends * self.response_wait_ms

    @property
    def answer_window_ms(self) -> int:
        """Decision 0170: after a PROPOSE, for how long an answer still arrives before
        the initiator's response wait ends."""
        return self.response_wait_ms - 2 * self.commit_airtime_ms

    @property
    def ask_wait_ms(self) -> int:
        """Decision 0170: without another PROPOSE for this long, the initiator has given up."""
        return 2 * self.response_wait_ms


def check_candidate(
    cfg: QsyConfig, candidate: QsyCandidate, dial_hz: int
) -> QsyRejectReason | None:
    """Decision 0101 point 8, for a candidate that another station proposes: reachable
    (else 3), then permitted (else 1); None passes.

    Permitted means an authorized channel profile whose ranges hold the whole
    passband. Without cross-band permission the same range must also hold the
    passband at the current dial, so a move never leaves its band."""
    low, high = (candidate.dial_hz + edge for edge in cfg.passband_hz)
    if not any(a <= low and high <= b for a, b in cfg.reachable_hz):
        return QsyRejectReason.LOCAL_RADIO_LIMITATION
    ranges = cfg.bands_hz.get(candidate.channel_profile, ())
    if candidate.channel_profile not in cfg.authorized:
        ranges = ()
    band = next(((a, b) for a, b in ranges if a <= low and high <= b), None)
    if band is None:
        return QsyRejectReason.FREQUENCY_NOT_PERMITTED
    here_low, here_high = (dial_hz + edge for edge in cfg.passband_hz)
    if not cfg.cross_band and not (band[0] <= here_low and here_high <= band[1]):
        return QsyRejectReason.FREQUENCY_NOT_PERMITTED
    return None


def choose(
    cfg: QsyConfig, candidates: tuple[QsyCandidate, ...], dial_hz: int
) -> int | QsyRejectReason:
    """The responder's choice: the index of the first candidate that passes, else
    the reason they all failed with when it is the same one, else reason 0."""
    reasons = []
    for index, candidate in enumerate(candidates):
        reason = check_candidate(cfg, candidate, dial_hz)
        if reason is None:
            return index
        reasons.append(reason)
    if len(set(reasons)) == 1:
        return reasons[0]
    return QsyRejectReason.NO_SUITABLE_CANDIDATE


def next_transition_id(last: int) -> int:
    """Decision 0101 point 14: 16-bit, from 1, skipping 0."""
    return last % 0xFFFF + 1


def _older(tid: int, than: int) -> bool:
    """Serial arithmetic on 16 bits (spec 12.2)."""
    return 0 < (than - tid) & 0xFFFF < 0x8000


# ------------------------------------------------------------------- events


@dataclass(frozen=True, slots=True)
class MoveRequested(Event):
    """The operator asks to move the session to one of ``candidates`` (initiator).
    ``sole_session``: whether this is the station's only session (point 16)."""

    candidates: tuple[QsyCandidate, ...]
    sole_session: bool


@dataclass(frozen=True, slots=True)
class Quiesced(Event):
    """No record of the session awaits an acknowledgement any longer (initiator)."""

    transition_id: int


@dataclass(frozen=True, slots=True)
class Proposed(Event):
    """A QSY_PROPOSE of the session, with what the responder needs to evaluate it:
    where the station is now, whether this is its only session (point 16) and whether
    it may go by itself where the checks pass."""

    frame: Frame
    dial_hz: int
    sole_session: bool
    by_itself: bool = True


@dataclass(frozen=True, slots=True)
class Decided(Event):
    """The operator's answer to a proposal (responder): the index of the candidate to
    go to, or None to stay."""

    index: int | None


@dataclass(frozen=True, slots=True)
class RetuneDone(Event):
    """The runtime's answer to ``Retune`` (decision 0101 point 7)."""

    transition_id: int
    ok: bool


@dataclass(frozen=True, slots=True)
class Abandon(Event):
    """The session has ended, or a local disconnect came while quiescing (point 18):
    the transaction stops and its timers are cancelled."""


# ------------------------------------------------------------------ actions


@dataclass(frozen=True, slots=True)
class Quiesce(Action):
    """Start no new records of the session; report ``Quiesced`` when none awaits
    an acknowledgement (initiator)."""

    transition_id: int


@dataclass(frozen=True, slots=True)
class QsyBegins(Action):
    """The session enters ``Phase.QSY``."""

    transition_id: int


@dataclass(frozen=True, slots=True)
class Retune(Action):
    """Move the station's radio; answered by ``RetuneDone``. Nothing is sent from
    the station until it has settled (point 17)."""

    transition_id: int
    dial_hz: int


@dataclass(frozen=True, slots=True)
class QsyFinished(Action):
    """The session leaves ``Phase.QSY``. ``moved``: connected on the new frequency.
    ``frame``: the responder's first initiator frame after its reply, for the
    session machine to handle next."""

    transition_id: int
    outcome: QsyOutcome
    moved: bool = False
    frame: Frame | None = None


@dataclass(frozen=True, slots=True)
class SendCommit(SendFrame):
    """A QSY_COMMIT. Once the instant is fixed, the runtime sets the remaining
    delay when the frame goes to the radio, so a repeat that waited in the queue
    still names the same instant (spec 12.3)."""

    instant_ms: int | None = None


# ------------------------------------------------------------------- states


class QsyPhase(enum.Enum):
    IDLE = "idle"  # no transaction: the session is CONNECTED or recovering
    QUIESCING = "quiescing"
    PROPOSED = "proposed"
    COMMIT_SENT = "commit_sent"
    ASKING = "asking"  # responder: the operator has not decided, or his answer waits
    ACCEPTED = "accepted"
    WAIT = "wait"
    RETUNING = "retuning"
    RENDEZVOUS = "rendezvous"
    RETURNING = "returning"


ACTIVE = frozenset(QsyPhase) - {QsyPhase.IDLE}

_TIMERS = ("quiesce", "wait", "instant", "ask", "accepted", "probe", "window")


@dataclass(frozen=True, slots=True)
class QsyState:
    session_id: int
    phase: QsyPhase = QsyPhase.IDLE
    transition_id: int = 0  # the current or last transaction
    candidates: tuple[QsyCandidate, ...] = ()
    index: int = 0  # the chosen candidate
    tries: int = 0  # sends of the frame being repeated
    instant_ms: int | None = None
    window_ms: int = 0  # the confirmation window
    answer: QsyAccept | QsyReject | None = None  # responder: cached for duplicates
    heard_ms: int = 0  # responder: when the proposal it asks about was last heard
    waiting: bool = False  # responder: the accepted wait has started
    replied: bool = False  # responder: a rendezvous probe has been answered
    probe_id: int = 0  # initiator: rendezvous probes


def _timer(name: str, tid: int) -> str:
    return f"qsy-{name}-{tid}"


def _fired(event: Event, name: str, state: QsyState) -> bool:
    return isinstance(event, TimerFired) and event.name == _timer(name, state.transition_id)


def _cancel(state: QsyState) -> tuple[Action, ...]:
    return tuple(CancelTimer(_timer(name, state.transition_id)) for name in _TIMERS)


def _finish(
    state: QsyState,
    outcome: QsyOutcome,
    *actions: Action,
    moved: bool = False,
    frame: Frame | None = None,
) -> Step[QsyState]:
    new = replace(state, phase=QsyPhase.IDLE, tries=0, instant_ms=None, replied=False)
    finished = QsyFinished(state.transition_id, outcome, moved, frame)
    return Step(new, (*_cancel(state), *actions, finished))


def _body[B](event: Event, kind: type[B], state: QsyState, from_responder: bool) -> B | None:
    """The body of a received frame of this session, from the given role, of the
    given type and this transaction; None otherwise."""
    if not isinstance(event, FrameReceived | DuplicateReceived):
        return None
    h, body = event.frame.header, event.frame.body
    if not isinstance(h, SessionHeader) or h.session_id != state.session_id:
        return None
    if h.dir_responder is not from_responder or not isinstance(body, kind):
        return None
    if getattr(body, "transition_id", None) != state.transition_id:
        return None
    return body


def _job(event: Event, kind: type, state: QsyState) -> bool | None:
    """Whether a frame's job ended on the air (True) or not (False), for this
    session's frame of the given type in this transaction; None for any other
    event, as for a received frame (``_body``)."""
    if isinstance(event, FrameSent) and event.frame is not None:
        frame, sent = event.frame, True
    elif isinstance(event, FrameNotSent):
        frame, sent = event.frame, False
    else:
        return None
    h, body = frame.header, frame.body
    if not isinstance(h, SessionHeader) or h.session_id != state.session_id:
        return None
    if not isinstance(body, kind) or getattr(body, "transition_id", None) != state.transition_id:
        return None
    return sent


class _Machine:
    responder: bool

    def __init__(self, config: QsyConfig) -> None:
        self.cfg = config

    def _send(self, state: QsyState, ftype: FrameType, body: Body) -> SendFrame:
        header = SessionHeader(ftype, state.session_id, 0, self.responder, False)
        return SendFrame(Frame(header, body))

    def _retune(self, state: QsyState, dial_hz: int, phase: QsyPhase) -> Step[QsyState]:
        return Step(replace(state, phase=phase), (Retune(state.transition_id, dial_hz),))

    def _return(self, state: QsyState, *actions: Action) -> Step[QsyState]:
        """Back to the discovery frequency after a failed retune or rendezvous."""
        back = self._retune(state, self.cfg.discovery_hz, QsyPhase.RETURNING)
        return Step(back.state, (*actions, *back.actions))

    def _returning(self, state: QsyState, event: Event, now_ms: int) -> Step[QsyState]:
        if not isinstance(event, RetuneDone) or event.transition_id != state.transition_id:
            return Step(state)
        if event.ok:
            return _finish(state, QsyOutcome.RECOVERY)
        return _finish(state, QsyOutcome.STRANDED, Notify("qsy_stranded"))


# --------------------------------------------------------------- initiator


class QsyInitiator(_Machine):
    """Decision 0101, initiator table, with 0102. One instance per session."""

    responder = False

    def step(self, state: QsyState, event: Event, now_ms: int) -> Step[QsyState]:
        if isinstance(event, Abandon):
            return Step(replace(state, phase=QsyPhase.IDLE), _cancel(state))
        if isinstance(event, MoveRequested):
            return self._move(state, event, now_ms)
        handler = {
            QsyPhase.QUIESCING: self._quiescing,
            QsyPhase.PROPOSED: self._proposed,
            QsyPhase.COMMIT_SENT: self._commit_sent,
            QsyPhase.WAIT: self._wait,
            QsyPhase.RETUNING: self._retuning,
            QsyPhase.RENDEZVOUS: self._rendezvous,
            QsyPhase.RETURNING: self._returning,
        }.get(state.phase)
        return Step(state) if handler is None else handler(state, event, now_ms)

    def _move(self, state: QsyState, event: MoveRequested, now_ms: int) -> Step[QsyState]:
        if state.phase is not QsyPhase.IDLE:
            return Step(state, (Notify("qsy_busy"),))
        if not event.sole_session:  # point 16
            return Step(
                state, (Notify("qsy_refused", int(QsyRejectReason.LOCAL_RADIO_LIMITATION)),)
            )
        named = event.candidates[:QSY_MAX_CANDIDATES]  # not checked: the operator's choice (0127)
        if not named:
            return Step(state, (Notify("qsy_no_candidate"),))
        tid = next_transition_id(state.transition_id)
        new = replace(state, phase=QsyPhase.QUIESCING, transition_id=tid, candidates=named)
        limit = StartTimer(_timer("quiesce", tid), now_ms + self.cfg.quiesce_limit_ms)
        return Step(new, (Quiesce(tid), limit))

    def _quiescing(self, state: QsyState, event: Event, now_ms: int) -> Step[QsyState]:
        done = isinstance(event, Quiesced) and event.transition_id == state.transition_id
        if not (done or _fired(event, "quiesce", state)):
            return Step(state)
        new = replace(state, phase=QsyPhase.PROPOSED, tries=1)
        cancel = CancelTimer(_timer("quiesce", state.transition_id))
        return Step(new, (cancel, QsyBegins(state.transition_id), self._propose(new)))

    def _propose(self, state: QsyState) -> SendFrame:
        window = self.cfg.response_wait_ms // 100
        body = QsyPropose(state.transition_id, window, state.candidates)
        return self._send(state, FrameType.QSY_PROPOSE, body)

    def _wait_timer(self, state: QsyState, now_ms: int) -> StartTimer:
        return StartTimer(_timer("wait", state.transition_id), now_ms + self.cfg.response_wait_ms)

    def _proposed(self, state: QsyState, event: Event, now_ms: int) -> Step[QsyState]:
        if _job(event, QsyPropose, state) is not None:  # 0102 point 1
            return Step(state, (self._wait_timer(state, now_ms),))
        if _fired(event, "wait", state):
            if state.tries <= self.cfg.proposal_retries:
                new = replace(state, tries=state.tries + 1)
                return Step(new, (self._propose(new),))
            return _finish(state, QsyOutcome.CONNECTED, Notify("qsy_no_answer"))
        accept = _body(event, QsyAccept, state, from_responder=True)
        if accept is not None and accept.index < len(state.candidates):
            new = replace(state, phase=QsyPhase.COMMIT_SENT, index=accept.index, tries=1)
            cancel = CancelTimer(_timer("wait", state.transition_id))
            return Step(new, (cancel, self._commit(new, now_ms)))
        reject = _body(event, QsyReject, state, from_responder=True)
        if reject is not None:
            return _finish(state, QsyOutcome.CONNECTED, Notify("qsy_rejected", reject.reason))
        return Step(state)

    def _commit(self, state: QsyState, now_ms: int) -> SendCommit:
        cfg = self.cfg
        remaining = cfg.delay_ms if state.instant_ms is None else state.instant_ms - now_ms
        body = QsyCommit(
            state.transition_id,
            state.index,
            max(0, remaining) // 100,
            cfg.confirmation_window_ms // 100,
            cfg.commit_retries + 1 - state.tries,
        )
        header = SessionHeader(FrameType.QSY_COMMIT, state.session_id, 0, False, False)
        return SendCommit(Frame(header, body), instant_ms=state.instant_ms)

    def _commit_sent(self, state: QsyState, event: Event, now_ms: int) -> Step[QsyState]:
        sent = _job(event, QsyCommit, state)
        if sent is not None:  # 0102 point 1: a job that did not go out fixes nothing
            actions: list[Action] = [self._wait_timer(state, now_ms)]
            if sent and state.instant_ms is None:  # 0101 point 4: the first on the air
                instant = now_ms + self.cfg.delay_ms
                state = replace(state, instant_ms=instant)
                actions.append(StartTimer(_timer("instant", state.transition_id), instant))
            return Step(state, tuple(actions))
        ack = _body(event, QsyCommitAck, state, from_responder=True)
        if ack is not None and ack.index == state.index and state.instant_ms is not None:
            cancel = CancelTimer(_timer("wait", state.transition_id))
            return Step(replace(state, phase=QsyPhase.WAIT), (cancel,))
        if _fired(event, "instant", state):  # 0102 point 4
            cancel = CancelTimer(_timer("wait", state.transition_id))
            return Step(
                replace(state, phase=QsyPhase.RETUNING), (cancel, self._to_candidate(state))
            )
        if _fired(event, "wait", state):
            if state.tries <= self.cfg.commit_retries:
                new = replace(state, tries=state.tries + 1)
                return Step(new, (self._commit(new, now_ms),))
            if state.instant_ms is not None:  # spec 12.3: move on schedule
                return Step(replace(state, phase=QsyPhase.WAIT))
            return _finish(state, QsyOutcome.CONNECTED, Notify("qsy_not_committed"))
        return Step(state)

    def _to_candidate(self, state: QsyState) -> Retune:
        return Retune(state.transition_id, state.candidates[state.index].dial_hz)

    def _wait(self, state: QsyState, event: Event, now_ms: int) -> Step[QsyState]:
        if _fired(event, "instant", state):
            return Step(replace(state, phase=QsyPhase.RETUNING), (self._to_candidate(state),))
        return Step(state)

    def _retuning(self, state: QsyState, event: Event, now_ms: int) -> Step[QsyState]:
        if not isinstance(event, RetuneDone) or event.transition_id != state.transition_id:
            return Step(state)
        if not event.ok:
            return self._return(state, Notify("qsy_retune_failed"))
        new = replace(state, phase=QsyPhase.RENDEZVOUS, window_ms=self.cfg.confirmation_window_ms)
        window = StartTimer(_timer("window", state.transition_id), now_ms + new.window_ms)
        step = self._probe(new, now_ms)
        return Step(step.state, (window, *step.actions))

    def _probe(self, state: QsyState, now_ms: int) -> Step[QsyState]:
        new = replace(state, probe_id=(state.probe_id + 1) & 0xFFFF)
        header = SessionHeader(FrameType.LINK_PROBE, state.session_id, 0, False, True)
        probe = SendFrame(Frame(header, LinkProbe(new.probe_id, state.transition_id, 0)))
        interval = now_ms + self.cfg.rendezvous_interval_ms
        return Step(new, (probe, StartTimer(_timer("probe", state.transition_id), interval)))

    def _rendezvous(self, state: QsyState, event: Event, now_ms: int) -> Step[QsyState]:
        if _body(event, LinkProbeReply, state, from_responder=True) is not None:
            return _finish(state, QsyOutcome.CONNECTED, Notify("qsy_moved"), moved=True)
        if _fired(event, "probe", state):
            return self._probe(state, now_ms)
        if _fired(event, "window", state):
            cancel = CancelTimer(_timer("probe", state.transition_id))
            return self._return(state, cancel, Notify("qsy_rendezvous_failed"))
        return Step(state)


# --------------------------------------------------------------- responder


class QsyResponder(_Machine):
    """Decision 0101, responder table, with 0102. One instance per session."""

    responder = True

    def step(self, state: QsyState, event: Event, now_ms: int) -> Step[QsyState]:
        if isinstance(event, Abandon):
            return Step(replace(state, phase=QsyPhase.IDLE), _cancel(state))
        if isinstance(event, Proposed | DuplicateReceived) and isinstance(
            event.frame.body, QsyPropose
        ):
            return self._propose(state, event, event.frame.header, event.frame.body, now_ms)
        handler = {
            QsyPhase.ASKING: self._asking,
            QsyPhase.ACCEPTED: self._accepted,
            QsyPhase.WAIT: self._wait,
            QsyPhase.RETUNING: self._retuning,
            QsyPhase.RENDEZVOUS: self._rendezvous,
            QsyPhase.RETURNING: self._returning,
        }.get(state.phase)
        return Step(state) if handler is None else handler(state, event, now_ms)

    def _propose(
        self,
        state: QsyState,
        event: Proposed | DuplicateReceived,
        h: object,
        body: QsyPropose,
        now_ms: int,
    ) -> Step[QsyState]:
        """Spec 12.4 and decision 0101 point 9."""
        if not isinstance(h, SessionHeader) or h.session_id != state.session_id or h.dir_responder:
            return Step(state)
        tid = body.transition_id
        if state.transition_id and tid == state.transition_id:
            if body.candidates != state.candidates:
                return Step(
                    state, (self._reject(state, tid, QsyRejectReason.CONFLICTING_DUPLICATE),)
                )
            if state.phase is QsyPhase.ASKING:
                return self._asked_again(replace(state, heard_ms=now_ms), now_ms)
            return Step(state, (self._answer(state),))
        if state.transition_id and _older(tid, state.transition_id):
            return Step(state)
        if state.phase is QsyPhase.ASKING:  # it gave that one up: this one comes again
            return self._not_awaited(state, event.frame)
        if state.phase in ACTIVE:
            reject = self._reject(state, tid, QsyRejectReason.ANOTHER_TRANSACTION_ACTIVE)
            return Step(state, (reject,))
        if not isinstance(event, Proposed):  # a duplicate of a proposal never evaluated
            return Step(state)
        return self._evaluate(state, event, body, now_ms)

    def _evaluate(
        self, state: QsyState, event: Proposed, body: QsyPropose, now_ms: int
    ) -> Step[QsyState]:
        tid = body.transition_id
        seen = replace(state, transition_id=tid, candidates=body.candidates)
        choice: int | QsyRejectReason = QsyRejectReason.LOCAL_RADIO_LIMITATION  # point 16
        if event.sole_session:
            choice = choose(self.cfg, body.candidates, event.dial_hz)
            goes = event.by_itself and not isinstance(choice, QsyRejectReason)
            if self.cfg.asks and not goes:
                new = replace(seen, phase=QsyPhase.ASKING, answer=None, heard_ms=now_ms)
                return Step(
                    new, (QsyBegins(tid), self._ask_timer(new, now_ms), Notify("qsy_asked"))
                )
            if not goes and not isinstance(choice, QsyRejectReason):
                choice = QsyRejectReason.OPERATOR_DECLINED
        if isinstance(choice, QsyRejectReason):
            reject = QsyReject(tid, int(choice))
            new = replace(seen, answer=reject)
            return Step(new, (self._answer(new), Notify("qsy_declined", int(choice))))
        accept = QsyAccept(tid, choice)
        new = replace(seen, phase=QsyPhase.ACCEPTED, index=choice, answer=accept, waiting=False)
        return Step(new, (QsyBegins(tid), self._answer(new)))

    def _ask_timer(self, state: QsyState, now_ms: int) -> StartTimer:
        return StartTimer(_timer("ask", state.transition_id), now_ms + self.cfg.ask_wait_ms)

    def _asking(self, state: QsyState, event: Event, now_ms: int) -> Step[QsyState]:
        if isinstance(event, Decided) and state.answer is None:
            if event.index is not None and not 0 <= event.index < len(state.candidates):
                return Step(state)
            decided = replace(state, answer=self._decision(state, event.index))
            if now_ms - state.heard_ms <= self.cfg.answer_window_ms:
                return self._answered(decided, now_ms)
            return Step(decided)  # it goes out after the next PROPOSE
        if _fired(event, "ask", state):
            return self._not_awaited(state)
        if isinstance(event, FrameReceived) and self._from_initiator(state, event.frame):
            return self._not_awaited(state, event.frame)
        return Step(state)

    def _decision(self, state: QsyState, index: int | None) -> QsyAccept | QsyReject:
        if index is None:
            return QsyReject(state.transition_id, int(QsyRejectReason.OPERATOR_DECLINED))
        return QsyAccept(state.transition_id, index)

    def _asked_again(self, state: QsyState, now_ms: int) -> Step[QsyState]:
        if state.answer is not None:
            return self._answered(state, now_ms)
        return Step(state, (self._ask_timer(state, now_ms),))

    def _answered(self, state: QsyState, now_ms: int) -> Step[QsyState]:
        """The operator's answer goes out."""
        if isinstance(state.answer, QsyReject):
            return _finish(state, QsyOutcome.CONNECTED, self._answer(state))
        assert state.answer is not None
        cancel = CancelTimer(_timer("ask", state.transition_id))
        new = replace(state, phase=QsyPhase.ACCEPTED, index=state.answer.index, waiting=False)
        return Step(new, (cancel, self._answer(new)))

    def _not_awaited(self, state: QsyState, frame: Frame | None = None) -> Step[QsyState]:
        """The initiator has given up. ``frame``, of the initiator, is handled next."""
        told = Notify("qsy_unanswered" if state.answer is None else "qsy_too_late")
        late = replace(state, answer=self._decision(state, None))
        return _finish(late, QsyOutcome.CONNECTED, told, frame=frame)

    def _answer(self, state: QsyState) -> SendFrame:
        answer = state.answer
        assert answer is not None
        ftype = FrameType.QSY_ACCEPT if isinstance(answer, QsyAccept) else FrameType.QSY_REJECT
        return self._send(state, ftype, answer)

    def _reject(self, state: QsyState, tid: int, reason: QsyRejectReason) -> SendFrame:
        """A REJECT that answers a conflict and is not cached (spec 12.4)."""
        return self._send(state, FrameType.QSY_REJECT, QsyReject(tid, int(reason)))

    def _accepted(self, state: QsyState, event: Event, now_ms: int) -> Step[QsyState]:
        if _job(event, QsyAccept, state) is not None and not state.waiting:  # 0102 point 2
            wait = StartTimer(
                _timer("accepted", state.transition_id), now_ms + self.cfg.accepted_wait_ms
            )
            return Step(replace(state, waiting=True), (wait,))
        if _fired(event, "accepted", state):
            return _finish(state, QsyOutcome.CONNECTED, Notify("qsy_no_commit"))
        commit = _body(event, QsyCommit, state, from_responder=False)
        if commit is not None and commit.index == state.index:
            instant = now_ms + commit.remaining_delay_100ms * 100  # 0101 point 5
            new = replace(
                state,
                phase=QsyPhase.WAIT,
                instant_ms=instant,
                window_ms=commit.confirmation_window_100ms * 100,
            )
            actions = (
                CancelTimer(_timer("accepted", state.transition_id)),
                self._commit_ack(new),
                StartTimer(_timer("instant", state.transition_id), instant),
            )
            return Step(new, actions)
        return Step(state)

    def _commit_ack(self, state: QsyState) -> SendFrame:
        return self._send(
            state, FrameType.QSY_COMMIT_ACK, QsyCommitAck(state.transition_id, state.index)
        )

    def _wait(self, state: QsyState, event: Event, now_ms: int) -> Step[QsyState]:
        commit = _body(event, QsyCommit, state, from_responder=False)
        if commit is not None and commit.index == state.index:
            assert state.instant_ms is not None
            implied = now_ms + commit.remaining_delay_100ms * 100
            actions: list[Action] = [self._commit_ack(state)]
            if abs(implied - state.instant_ms) > self.cfg.relative_timing_bound_ms:
                actions.append(Notify("qsy_timing_mismatch"))
            return Step(state, tuple(actions))  # spec 12.4: the instant never moves
        if _fired(event, "instant", state):
            dial = state.candidates[state.index].dial_hz
            return self._retune(state, dial, QsyPhase.RETUNING)
        return Step(state)

    def _retuning(self, state: QsyState, event: Event, now_ms: int) -> Step[QsyState]:
        if not isinstance(event, RetuneDone) or event.transition_id != state.transition_id:
            return Step(state)
        if not event.ok:
            return self._return(state, Notify("qsy_retune_failed"))
        window = StartTimer(_timer("window", state.transition_id), now_ms + state.window_ms)
        return Step(replace(state, phase=QsyPhase.RENDEZVOUS, replied=False), (window,))

    def _rendezvous(self, state: QsyState, event: Event, now_ms: int) -> Step[QsyState]:
        probe = _body(event, LinkProbe, state, from_responder=False)
        if probe is not None:
            reply = LinkProbeReply(probe.probe_id, state.transition_id, 0, None, self.cfg.credit)
            send = self._send(state, FrameType.LINK_PROBE_REPLY, reply)
            return Step(replace(state, replied=True), (send,))
        if _fired(event, "window", state):
            return self._return(state, Notify("qsy_rendezvous_failed"))
        if (
            state.replied
            and isinstance(event, FrameReceived)
            and self._from_initiator(state, event.frame)
        ):
            return _finish(
                state, QsyOutcome.CONNECTED, Notify("qsy_moved"), moved=True, frame=event.frame
            )
        return Step(state)

    def _from_initiator(self, state: QsyState, frame: Frame) -> bool:
        h = frame.header
        return (
            isinstance(h, SessionHeader)
            and h.session_id == state.session_id
            and not h.dir_responder
        )
