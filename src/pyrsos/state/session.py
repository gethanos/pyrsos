# SPDX-License-Identifier: AGPL-3.0-or-later
"""Session initiator and responder machines (spec 6, 8, 9.1-9.3; T3.1).

Both are pure (Guide 6.3): ``step(state, event, now_ms)`` returns the next
state and the actions to perform. Frames they build carry sequence number 0;
the runtime stamps each new frame with the next number of its sequence space
when it sends it (spec 4.4, T3.6). Frames the machines receive have passed
validation steps 1 to 8 (spec 5.4), and the machines still check that a
frame belongs to their peer, request or session before acting on it.

Liveness detection, data and channels are other machines. This one reacts
to their conclusions through events: ``LinkLost`` from silence detection
(T3.4), ``QsyStarted`` and ``QsyEnded`` from the QSY machine (M6, decisions
0101, 0102). ``Delivered`` hands a session frame that also carries data on to
the rest of the transport; ``ToQsy`` hands the QSY machine its frames, so a
QSY frame reaches it only through this machine: never while DISCONNECTING.
"""

from __future__ import annotations

import enum
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType

from pyrsos.codec import (
    Disconnect,
    DisconnectAck,
    DiscoveryHeader,
    Frame,
    LinkProbe,
    LinkProbeReply,
    ProfileRef,
    Resume,
    ResumeAck,
    SessionAccept,
    SessionHeader,
    SessionReject,
    SessionRequest,
)
from pyrsos.codec.callsign import compare_callsigns
from pyrsos.codec.frames import Body, ChannelRequest, ChannelResult
from pyrsos.codec.registry import (
    Capability,
    FrameType,
    ResumeCause,
    ResumeStatus,
    SessionRejectReason,
)
from pyrsos.state.interface import (
    Action,
    CancelTimer,
    Event,
    Notify,
    SendFrame,
    StartBackoff,
    StartTimer,
    Step,
    TimerFired,
)

# ------------------------------------------------------------------- config


# How long a station waits for the answer to a control frame before repeating it:
# a short burst each way in the robust mode (about 2.5 s each on Pyrsos-SIM),
# channel access at each end (listen 0.3 s, backoff up to 2 s), turnaround and
# delay, with margin (decision 0031). A simulation value, recalibrated after RF trials.
RESPONSE_WAIT_MS = 15_000


@dataclass(frozen=True, slots=True)
class SessionTimers:
    """Spec 9.4 simulation defaults, plus the waits the spec leaves to the profile."""

    request_retries: int = 4
    request_backoff_base_ms: int = 3_000
    request_backoff_cap_ms: int = 60_000
    response_wait_ms: int = RESPONSE_WAIT_MS  # before a retry of SESSION_REQUEST
    operator_ms: int = 60_000
    accepted_idle_ms: int = 120_000
    keepalive_ms: int = 300_000
    probe_wait_ms: int = RESPONSE_WAIT_MS  # for a LINK_PROBE_REPLY before the next probe
    probe_limit: int = 3  # spec 8.2: unanswered probes before the link is lost
    traffic_silence_ms: int = 120_000  # spec 8.2: the shorter silence timeout under traffic
    recovery_attempts: int = 8
    recovery_budget_ms: int = 180_000
    recovery_first_gap_ms: int = 10_000
    recovery_cap_ms: int = 60_000
    relative_timing_bound_ms: int = 2_000
    disconnect_retries: int = 3
    disconnect_wait_ms: int = RESPONSE_WAIT_MS

    @property
    def silence_ms(self) -> int:
        """Spec 8.2, 9.4: three keepalive intervals."""
        return 3 * self.keepalive_ms

    @property
    def passive_deadline_ms(self) -> int:
        """Spec 8.3: initiator budget plus twice the relative timing bound."""
        return self.recovery_budget_ms + 2 * self.relative_timing_bound_ms

    def request_jitter_ms(self, attempt: int) -> int:
        """Spec 6.2: exponential, base 3 s, capped at 60 s, full jitter."""
        return min(self.request_backoff_cap_ms, self.request_backoff_base_ms << attempt)

    def recovery_jitter_ms(self, attempt: int) -> int:
        return min(self.recovery_cap_ms, self.recovery_first_gap_ms << attempt)


@dataclass(frozen=True, slots=True)
class StationConfig:
    """What this station offers and accepts in session setup."""

    callsign: str
    link_profiles: tuple[ProfileRef, ...]  # supported, each in exactly this version
    capabilities: Capability
    max_record: int
    credit: int
    timers: SessionTimers = field(default_factory=SessionTimers)


# ------------------------------------------------------------------- events


@dataclass(frozen=True, slots=True)
class Connect(Event):
    """The local operator or application asks for a session (initiator IDLE).

    ``request_id`` and ``initiator_half`` are random and nonzero, drawn by the
    runtime (Guide 6.3); the half is distinct from the station's open sessions.
    """

    peer: str
    request_id: int
    initiator_half: int
    link_offers: tuple[ProfileRef, ...]
    channels: tuple[ChannelRequest, ...] = ()


@dataclass(frozen=True, slots=True)
class FrameReceived(Event):
    frame: Frame


@dataclass(frozen=True, slots=True)
class AcceptRequest(Event):
    """Policy or operator accepts the pending request (responder).

    ``responder_half`` is random, nonzero and distinct from this station's
    open sessions; ``channels`` answers every requested channel in order."""

    responder_half: int
    channels: tuple[ChannelResult, ...]


@dataclass(frozen=True, slots=True)
class DeclineRequest(Event):
    """Policy or operator declines, or the station cannot serve (spec 6.5)."""

    reason: int
    retry_after_s: int = 0


@dataclass(frozen=True, slots=True)
class LinkLost(Event):
    """Silence detection concluded the link is lost (spec 8.2, T3.4)."""


@dataclass(frozen=True, slots=True)
class FrameSent(Event):
    """This station's frame is on the air (decision 0030): idle time restarts.
    ``frame`` is the frame as sent, sequence number included."""

    frame: Frame | None = None


@dataclass(frozen=True, slots=True)
class FrameNotSent(Event):
    """A frame handed to the radio did not go on the air: its burst failed,
    was cancelled, or was dropped for a busy channel (decision 0033)."""

    frame: Frame


@dataclass(frozen=True, slots=True)
class FrameTooLong(Event):
    """A discovery frame is longer than the link profile carries: it can never be
    sent (decision 0125)."""

    frame: Frame


@dataclass(frozen=True, slots=True)
class RecordsOutstanding(Event):
    """The record machines have, or no longer have, records awaiting an answer
    (spec 8.2: the shorter silence timeout applies under traffic)."""

    outstanding: bool


@dataclass(frozen=True, slots=True)
class DuplicateReceived(Event):
    """A frame the anti-replay window found to be a duplicate (spec 4.4 step 4):
    only the mandatory duplicate response of spec 9.3 follows."""

    frame: Frame


@dataclass(frozen=True, slots=True)
class ProbeNow(Event):
    """Send a polled LINK_PROBE now, e.g. to poll record status (spec 8.1, 7.6)."""


@dataclass(frozen=True, slots=True)
class LocalDisconnect(Event):
    reason: int = 1  # spec 8.5: operator request


@dataclass(frozen=True, slots=True)
class LocalLeave(Event):
    """The session ends here at once and the peer is told nothing, since it is not
    where the station goes (decision 0128)."""


@dataclass(frozen=True, slots=True)
class QsyWanted(Event):
    """The initiator wants to move the session (spec 12): answered with ``StartQsy``
    when QSY was negotiated."""


@dataclass(frozen=True, slots=True)
class QsyStarted(Event):
    """The QSY machine has proposed (initiator) or accepted (responder): the session
    enters ``Phase.QSY`` (decision 0101 points 1 and 10)."""

    transition_id: int


class QsyOutcome(enum.Enum):
    """How a QSY transaction hands the session back (decision 0101 point 11)."""

    CONNECTED = "connected"  # on the new frequency, or on the old one with no move
    RECOVERY = "recovery"  # back on the discovery frequency after a failed rendezvous
    STRANDED = "stranded"  # the return failed; the station sends nothing (point 7)


@dataclass(frozen=True, slots=True)
class QsyEnded(Event):
    """The QSY machine is done (spec 12.5). ``moved``: connected on the new frequency."""

    transition_id: int
    outcome: QsyOutcome
    moved: bool = False


# ------------------------------------------------------------------ actions


@dataclass(frozen=True, slots=True)
class Delivered(Action):
    """A valid session frame for the rest of the transport to process."""

    frame: Frame


@dataclass(frozen=True, slots=True)
class BecomeResponder(Action):
    """Glare (spec 6.7): this station is higher, drops its own request and
    handles the peer's as responder, auto-accepting it."""

    request: Frame


@dataclass(frozen=True, slots=True)
class RequestRobustMode(Action):
    """Ask the link profile to fall back to its robust mode (spec 8.3)."""


@dataclass(frozen=True, slots=True)
class StartQsy(Action):
    """QSY was negotiated: the QSY machine may start a transaction (spec 12)."""


@dataclass(frozen=True, slots=True)
class ToQsy(Action):
    """A frame of the session for the QSY machine: a QSY frame, or in ``Phase.QSY``
    any frame but DISCONNECT. ``duplicate``: a link-level repeat (decision 0076)."""

    frame: Frame
    duplicate: bool = False


# ------------------------------------------------------------------- states


class Phase(enum.Enum):
    IDLE = "idle"
    REQUEST_SENT = "request_sent"  # initiator
    REQUEST_RECEIVED = "request_received"  # responder
    ACCEPTED = "accepted"  # responder
    CONNECTED = "connected"
    QSY = "qsy"  # while the QSY machine runs a transaction (decision 0101)
    LINK_RECOVERY = "link_recovery"
    DISCONNECTING = "disconnecting"
    CLOSED = "closed"


@dataclass(frozen=True, slots=True)
class SessionState:
    phase: Phase = Phase.IDLE
    peer: str = ""
    request: SessionRequest | None = None
    accept: SessionAccept | None = None  # negotiated (initiator) or cached (responder)
    reject: SessionReject | None = None  # cached (responder)
    attempts: int = 0  # request retries, RESUME attempts or DISCONNECT retries
    since_ms: int = 0  # start of LINK_RECOVERY
    probe_id: int = 0
    disconnect_reason: int = 0
    probes_unanswered: int = 0  # initiator, spec 8.2
    probe_queued: int | None = None  # the ID of the last of them until its job ends (0120)
    outstanding: bool = False  # records awaiting an answer
    # Replies to the peer's recent probes, newest last, for their duplicates (spec
    # 8.1, 9.3): a duplicate of an older probe still gets its own reply (0076).
    probe_replies: tuple[LinkProbeReply, ...] = ()
    qsy_id: int = 0  # the last QSY transaction this session entered
    resume_qsy: bool = False  # recovering after a failed QSY: RESUME cause 1 (spec 12.5)
    held_disconnect: int | None = None  # a local disconnect waiting out Phase.QSY (point 18)

    @property
    def session_id(self) -> int | None:
        return None if self.accept is None else self.accept.session_id


# ----------------------------------------------------------------- helpers

_TIMERS = (
    "request",
    "operator",
    "idle",
    "keepalive",
    "silence",
    "recovery",
    "passive",
    "disconnect",
    "cache",
)


def _cancel_all() -> tuple[Action, ...]:
    return tuple(CancelTimer(name) for name in _TIMERS)


def _discovery(cfg: StationConfig, peer: str, ftype: FrameType, body: Body) -> SendFrame:
    return SendFrame(Frame(DiscoveryHeader(ftype, 0, cfg.callsign, peer), body))


def _session(
    state: SessionState, responder: bool, ftype: FrameType, body: Body, poll: bool = False
) -> SendFrame:
    assert state.session_id is not None
    header = SessionHeader(ftype, state.session_id, 0, responder, poll)
    return SendFrame(Frame(header, body))


def _from_peer(state: SessionState, frame: Frame) -> bool:
    h = frame.header
    return isinstance(h, DiscoveryHeader) and h.source == state.peer


def _in_session(state: SessionState, frame: Frame, from_responder: bool) -> bool:
    """A session-envelope frame of this session sent by the given role (spec 5.4 step 6)."""
    h = frame.header
    return (
        isinstance(h, SessionHeader)
        and h.session_id == state.session_id
        and h.dir_responder is from_responder
    )


def _shows_live_session(frame: Frame) -> bool:
    """Whether a session frame from the peer shows its session is still open, so
    that it may end link recovery (spec 8.3 step 4, revision 12). CALLSIGN_ID does
    not: it identifies a station, and a closing station sends a final one after its
    session has ended (8.4). DISCONNECT is handled before this, as 8.5 says."""
    return frame.header.type != FrameType.CALLSIGN_ID


_QSY_FRAMES = frozenset(
    {
        FrameType.QSY_PROPOSE,
        FrameType.QSY_ACCEPT,
        FrameType.QSY_REJECT,
        FrameType.QSY_COMMIT,
        FrameType.QSY_COMMIT_ACK,
    }
)


def _is_qsy(frame: Frame) -> bool:
    return frame.header.type in _QSY_FRAMES


def _disconnect_received(state: SessionState, frame: Frame) -> bool:
    """A DISCONNECT whose callsign matches the stored peer (spec 8.5, L06)."""
    body = frame.body
    return isinstance(body, Disconnect) and body.callsign == state.peer


def _close(
    state: SessionState, *actions: Action, kind: str = "closed", reason: int | None = None
) -> Step[SessionState]:
    return Step(
        replace(state, phase=Phase.CLOSED), (*_cancel_all(), *actions, Notify(kind, reason))
    )


def _leave(state: SessionState) -> Step[SessionState]:
    if state.phase in (Phase.IDLE, Phase.CLOSED):
        return Step(state)
    return _close(state, kind="left")


# --------------------------------------------------------------- initiator


class Initiator:
    """Spec 9.1. One instance per session attempt; ``state.peer`` is fixed by ``Connect``."""

    def __init__(self, config: StationConfig) -> None:
        self.cfg = config

    def step(self, state: SessionState, event: Event, now_ms: int) -> Step[SessionState]:
        if isinstance(event, LocalLeave):
            return _leave(state)
        if isinstance(event, RecordsOutstanding) and state.phase is not Phase.CONNECTED:
            return Step(replace(state, outstanding=event.outstanding))
        handler = {
            Phase.IDLE: self._idle,
            Phase.REQUEST_SENT: self._request_sent,
            Phase.CONNECTED: self._connected,
            Phase.QSY: self._qsy,
            Phase.LINK_RECOVERY: self._recovery,
            Phase.DISCONNECTING: self._disconnecting,
            Phase.CLOSED: self._closed,
        }[state.phase]
        return handler(state, event, now_ms)

    # IDLE --------------------------------------------------------------

    def _idle(self, state: SessionState, event: Event, now_ms: int) -> Step[SessionState]:
        if not isinstance(event, Connect):
            return Step(state)
        request = SessionRequest(
            event.request_id,
            event.initiator_half,
            self.cfg.capabilities,
            self.cfg.max_record,
            self.cfg.credit,
            event.link_offers,
            event.channels,
            (),
        )
        new = replace(state, phase=Phase.REQUEST_SENT, peer=event.peer, request=request, attempts=0)
        return Step(new, (self._send_request(new), self._request_timer(0)))

    def _send_request(self, state: SessionState) -> SendFrame:
        assert state.request is not None
        return _discovery(self.cfg, state.peer, FrameType.SESSION_REQUEST, state.request)

    def _request_timer(self, attempt: int) -> StartBackoff:
        t = self.cfg.timers
        return StartBackoff("request", t.response_wait_ms, t.request_jitter_ms(attempt))

    # REQUEST_SENT ------------------------------------------------------

    def _request_sent(self, state: SessionState, event: Event, now_ms: int) -> Step[SessionState]:
        assert state.request is not None
        if isinstance(event, LocalDisconnect):
            # The application gives up before any answer (decision 0046): the request
            # is withdrawn and nothing more is sent. A SESSION_ACCEPT arriving later
            # matches no request; the responder's accepted-idle deadline (9.2)
            # closes its side.
            return _close(state, kind="cancelled")
        if isinstance(event, FrameTooLong):  # decision 0125: no repeat would be shorter
            return _close(state, kind="frame_too_long")
        if isinstance(event, TimerFired) and event.name == "request":
            if state.attempts >= self.cfg.timers.request_retries:
                return _close(state, kind="failed")
            new = replace(state, attempts=state.attempts + 1)
            return Step(new, (self._send_request(new), self._request_timer(new.attempts)))
        if not isinstance(event, FrameReceived) or not _from_peer(state, event.frame):
            return Step(state)
        body = event.frame.body
        if isinstance(body, SessionAccept) and body.request_id == state.request.request_id:
            return self._accepted(state, body, now_ms)
        if isinstance(body, SessionReject) and body.request_id == state.request.request_id:
            return Step(
                replace(state, phase=Phase.CLOSED),
                (*_cancel_all(), Notify("rejected", body.reason, body.retry_after)),
            )
        if isinstance(body, SessionRequest):
            return self._glare(state, event.frame)
        return Step(state)

    def _accepted(
        self, state: SessionState, accept: SessionAccept, now_ms: int
    ) -> Step[SessionState]:
        assert state.request is not None
        request = state.request
        valid = (
            accept.session_id >> 16 == request.initiator_half
            and accept.session_id & 0xFFFF != 0
            and accept.link in request.link_offers
            and accept.capabilities & ~request.capabilities == 0
            and len(accept.channels) == len(request.channels)
        )
        if not valid:  # spec 6.4: fail locally and send nothing
            return _close(state, kind="unsupported_feature")
        # The first session frame confirms the session and polls for a reply; until
        # one arrives it is an unanswered probe (spec 6.6, 8.2).
        new = replace(state, phase=Phase.CONNECTED, accept=accept, attempts=0)
        probe = self._probe(new, now_ms)
        return Step(probe.state, (CancelTimer("request"), *probe.actions, Notify("connected")))

    def _glare(self, state: SessionState, frame: Frame) -> Step[SessionState]:
        # Spec 6.7: the lower callsign keeps its own request.
        if compare_callsigns(self.cfg.callsign, state.peer) < 0:
            return Step(state)
        return Step(replace(state, phase=Phase.CLOSED), (*_cancel_all(), BecomeResponder(frame)))

    # CONNECTED ---------------------------------------------------------

    def _connected(self, state: SessionState, event: Event, now_ms: int) -> Step[SessionState]:
        t = self.cfg.timers
        if isinstance(event, TimerFired) and event.name == "keepalive":
            if state.probe_queued is not None or state.probes_unanswered >= t.probe_limit:
                return self._start_recovery(state, now_ms)  # spec 8.2
            return self._probe(state, now_ms)
        if isinstance(event, TimerFired) and event.name == "silence":
            return self._start_recovery(state, now_ms)  # spec 8.2: silence under traffic
        if isinstance(event, FrameSent | FrameNotSent) and _probe_ended(state, event.frame):
            # Its job ended, on the air or not: the wait for the reply starts (0120).
            new = replace(state, probe_queued=None)
            return Step(new, (StartTimer("keepalive", now_ms + t.probe_wait_ms),))
        if isinstance(event, FrameSent):
            if state.probes_unanswered:  # waiting for a reply: keep that timer
                return Step(state)
            return Step(state, (StartTimer("keepalive", now_ms + t.keepalive_ms),))
        if isinstance(event, RecordsOutstanding):
            new = replace(state, outstanding=event.outstanding)
            if event.outstanding == state.outstanding:
                return Step(new)
            if event.outstanding:
                return Step(new, (StartTimer("silence", now_ms + t.traffic_silence_ms),))
            return Step(new, (CancelTimer("silence"),))
        if isinstance(event, ProbeNow):
            new = replace(state, probe_id=(state.probe_id + 1) & 0xFFFF)
            poll = LinkProbe(new.probe_id, 0, 0)
            return Step(new, (_session(new, False, FrameType.LINK_PROBE, poll, poll=True),))
        if isinstance(event, LinkLost):
            return self._start_recovery(state, now_ms)
        if isinstance(event, QsyWanted):
            assert state.accept is not None
            if not state.accept.capabilities & Capability.QSY:
                return Step(state, (Notify("qsy_not_negotiated"),))
            return Step(state, (StartQsy(),))
        if isinstance(event, QsyStarted):
            stop = (CancelTimer("keepalive"), CancelTimer("silence"))
            return Step(replace(state, phase=Phase.QSY, qsy_id=event.transition_id), stop)
        if isinstance(event, LocalDisconnect):
            return self._disconnect(state, event.reason, responder=False)
        if isinstance(event, DuplicateReceived):
            if _in_session(state, event.frame, True) and _is_qsy(event.frame):
                return Step(state, (ToQsy(event.frame, duplicate=True),))
            return _duplicate_probe(state, event.frame, responder=False)
        if isinstance(event, FrameReceived) and _in_session(state, event.frame, True):
            frame = event.frame
            if _disconnect_received(state, frame):
                return _ack_disconnect(state, frame, responder=False)
            received = frame.body
            if isinstance(received, LinkProbeReply) and not _awaited(state, received):
                # Spec 8.1: a reply to an unknown or expired probe changes nothing,
                # not even the timers (decision 0076).
                return Step(state)
            alive = self._alive(state, now_ms, answers_probes=isinstance(received, LinkProbeReply))
            if isinstance(received, LinkProbe):  # the responder polls too (spec 8.1, 7.6)
                state, reply = _answer_probe(alive.state, received, self.cfg.credit)
                answer = _session(state, False, FrameType.LINK_PROBE_REPLY, reply)
                return Step(state, (*alive.actions, answer, Delivered(frame)))
            onward = ToQsy(frame) if _is_qsy(frame) else Delivered(frame)
            return Step(alive.state, (*alive.actions, onward))
        return Step(state)

    def _probe(self, state: SessionState, now_ms: int) -> Step[SessionState]:
        """A probe that has to be answered. The wait for its reply starts when its job
        ends, however long it waits for the channel (decision 0120). A job that has not
        ended after the silence timeout never will: the link counts as lost then."""
        new = replace(
            state,
            probe_id=(state.probe_id + 1) & 0xFFFF,
            probes_unanswered=state.probes_unanswered + 1,
        )
        new = replace(new, probe_queued=new.probe_id)
        probe = LinkProbe(new.probe_id, 0, 0)
        send = _session(new, False, FrameType.LINK_PROBE, probe, poll=True)
        return Step(new, (send, StartTimer("keepalive", now_ms + self.cfg.timers.silence_ms)))

    def _alive(
        self, state: SessionState, now_ms: int, answers_probes: bool = True
    ) -> Step[SessionState]:
        """The link shows life (spec 8.2): a valid, non-duplicate frame from the
        responder, a resume or a completed QSY. The silence timer is refreshed.
        Only a reply to a probe still awaited answers the probes;
        any other frame restarts the keepalive interval only when no probe is
        waiting, so that three unanswered probes still mean the link is lost,
        however much else arrives (decision 0076)."""
        t = self.cfg.timers
        actions: list[Action] = []
        if state.outstanding:
            actions.append(StartTimer("silence", now_ms + t.traffic_silence_ms))
        if answers_probes:  # the awaited reply, or the link confirmed another way
            state = replace(state, probes_unanswered=0, probe_queued=None)
        if not state.probes_unanswered:
            actions.append(StartTimer("keepalive", now_ms + t.keepalive_ms))
        return Step(state, tuple(actions))

    def _qsy(self, state: SessionState, event: Event, now_ms: int) -> Step[SessionState]:
        if isinstance(event, QsyEnded) and event.transition_id == state.qsy_id:
            return self._qsy_ended(state, event, now_ms)
        return _in_qsy(state, event, responder=False)

    def _qsy_ended(self, state: SessionState, event: QsyEnded, now_ms: int) -> Step[SessionState]:
        if event.outcome is not QsyOutcome.CONNECTED:  # spec 12.5: RESUME cause 1
            return self._start_recovery(replace(state, resume_qsy=True), now_ms)
        if state.held_disconnect is not None:  # point 18: it goes out now
            return self._disconnect(
                replace(state, held_disconnect=None), state.held_disconnect, False
            )
        new = replace(state, phase=Phase.CONNECTED, probes_unanswered=0)
        if not event.moved:
            return self._alive(new, now_ms)
        # Decision 0101 point 15: after the rendezvous, a polled probe at once, which
        # completes the responder's rendezvous and polls record status (spec 8.1).
        new = replace(new, probe_id=(new.probe_id + 1) & 0xFFFF)
        alive = self._alive(new, now_ms)
        probe = LinkProbe(new.probe_id, 0, 0)
        poll = _session(alive.state, False, FrameType.LINK_PROBE, probe, poll=True)
        return Step(alive.state, (poll, *alive.actions))

    def _start_recovery(self, state: SessionState, now_ms: int) -> Step[SessionState]:
        # Spec 8.3 steps 1-3: stop new data (the transport sees LINK_RECOVERY),
        # fall back to robust, send RESUME.
        new = replace(state, phase=Phase.LINK_RECOVERY, attempts=1, since_ms=now_ms)
        return Step(
            new,
            (
                CancelTimer("keepalive"),
                CancelTimer("silence"),
                RequestRobustMode(),
                self._resume(new),
                StartBackoff("recovery", 0, self.cfg.timers.recovery_jitter_ms(0)),
                Notify("link_lost"),
            ),
        )

    def _resume(self, state: SessionState) -> SendFrame:
        assert state.session_id is not None
        body = Resume(state.session_id, ResumeCause.LINK_LOSS, 0)
        if state.resume_qsy:  # spec 12.5, decision 0102 point 5
            body = Resume(state.session_id, ResumeCause.QSY_FAILURE, state.qsy_id)
        return _discovery(self.cfg, state.peer, FrameType.RESUME, body)

    # LINK_RECOVERY -----------------------------------------------------

    def _recovery(self, state: SessionState, event: Event, now_ms: int) -> Step[SessionState]:
        t = self.cfg.timers
        if isinstance(event, LocalDisconnect):  # abandon recovery (decision 0071)
            return _close(state, kind="unconfirmed_records")
        if isinstance(event, TimerFired) and event.name == "recovery":
            within = now_ms - state.since_ms < t.recovery_budget_ms
            if state.attempts >= t.recovery_attempts or not within:
                return _close(state, kind="unconfirmed_records")
            new = replace(state, attempts=state.attempts + 1)
            jitter = t.recovery_jitter_ms(state.attempts)
            return Step(new, (self._resume(new), StartBackoff("recovery", 0, jitter)))
        if not isinstance(event, FrameReceived):
            return Step(state)
        body = event.frame.body
        if isinstance(body, ResumeAck) and _from_peer(state, event.frame):
            if body.session_id != state.session_id:
                return Step(state)
            if body.status is ResumeStatus.RESUMED:
                return self._resumed(state, now_ms)
            return _close(state, kind="unconfirmed_records", reason=int(body.status))
        frame = event.frame
        if _in_session(state, frame, True):
            if _disconnect_received(state, frame):  # 8.5 before 8.3: the peer is closing
                return _ack_disconnect(state, frame, responder=False)
            if not _shows_live_session(frame):
                return Step(state)  # identification, not a live session (decision 0073)
            step = self._resumed(state, now_ms)
            return Step(step.state, (*step.actions, Delivered(frame)))
        return Step(state)

    def _resumed(self, state: SessionState, now_ms: int) -> Step[SessionState]:
        # Spec 8.3 step 4: back to CONNECTED, poll for RECORD_ACK state.
        state = replace(state, resume_qsy=False)
        if state.held_disconnect is not None:  # decision 0101 point 18: through recovery
            step = self._disconnect(
                replace(state, held_disconnect=None), state.held_disconnect, False
            )
            return Step(step.state, (CancelTimer("recovery"), *step.actions, Notify("resumed")))
        alive = self._alive(
            replace(
                state, phase=Phase.CONNECTED, attempts=0, probe_id=(state.probe_id + 1) & 0xFFFF
            ),
            now_ms,
        )
        new = alive.state
        probe = _session(new, False, FrameType.LINK_PROBE, LinkProbe(new.probe_id, 0, 0), poll=True)
        return Step(new, (CancelTimer("recovery"), probe, *alive.actions, Notify("resumed")))

    # DISCONNECT --------------------------------------------------------

    def _disconnect(self, state: SessionState, reason: int, responder: bool) -> Step[SessionState]:
        return _start_disconnect(self.cfg, state, reason, responder)

    def _disconnecting(self, state: SessionState, event: Event, now_ms: int) -> Step[SessionState]:
        return _disconnecting(self.cfg, state, event, responder=False)

    def _closed(self, state: SessionState, event: Event, now_ms: int) -> Step[SessionState]:
        return _closed_session(state, event, responder=False)


# --------------------------------------------------------------- responder


class Responder:
    """Spec 9.2. One instance per incoming request."""

    def __init__(self, config: StationConfig) -> None:
        self.cfg = config

    def step(self, state: SessionState, event: Event, now_ms: int) -> Step[SessionState]:
        if isinstance(event, LocalLeave):
            return _leave(state)
        if isinstance(event, RecordsOutstanding):
            return self._outstanding(state, event.outstanding, now_ms)
        handler = {
            Phase.IDLE: self._idle,
            Phase.REQUEST_RECEIVED: self._request_received,
            Phase.ACCEPTED: self._accepted,
            Phase.CONNECTED: self._connected,
            Phase.QSY: self._qsy,
            Phase.LINK_RECOVERY: self._recovery,
            Phase.DISCONNECTING: self._disconnecting,
            Phase.CLOSED: self._closed,
        }.get(state.phase, _ignore)
        return handler(state, event, now_ms)

    # IDLE --------------------------------------------------------------

    def _idle(self, state: SessionState, event: Event, now_ms: int) -> Step[SessionState]:
        if not isinstance(event, FrameReceived):
            return Step(state)
        h, body = event.frame.header, event.frame.body
        if not isinstance(h, DiscoveryHeader) or not isinstance(body, SessionRequest):
            return Step(state)
        if h.destination != self.cfg.callsign:
            return Step(state)
        new = replace(state, peer=h.source, request=body)
        if self._link(body) is None:  # spec 6.5 reason 2, at once (S04)
            return self._reject(new, 2, 0, now_ms)
        t = self.cfg.timers
        return Step(
            replace(new, phase=Phase.REQUEST_RECEIVED),
            (Notify("request"), StartTimer("operator", now_ms + t.operator_ms)),
        )

    def _link(self, request: SessionRequest) -> ProfileRef | None:
        """Spec 6.4: the first offer, in the initiator's order, supported in that exact version."""
        return next((p for p in request.link_offers if p in self.cfg.link_profiles), None)

    # REQUEST_RECEIVED --------------------------------------------------

    def _request_received(
        self, state: SessionState, event: Event, now_ms: int
    ) -> Step[SessionState]:
        assert state.request is not None
        if isinstance(event, AcceptRequest):
            return self._accept(state, event, now_ms)
        if isinstance(event, DeclineRequest):
            return self._reject(state, event.reason, event.retry_after_s, now_ms)
        if isinstance(event, TimerFired) and event.name == "operator":
            return self._reject(state, 4, 0, now_ms)  # spec 6.5: operator did not answer
        if isinstance(event, LocalDisconnect):  # Close on a pending call: declined (0071)
            return self._reject(state, 4, 0, now_ms)
        return Step(state)  # a duplicate request while deciding: nothing cached yet

    def _accept(self, state: SessionState, event: AcceptRequest, now_ms: int) -> Step[SessionState]:
        request = state.request
        assert request is not None
        if not 0 < event.responder_half <= 0xFFFF or len(event.channels) != len(request.channels):
            raise ValueError("responder half must be nonzero and every channel answered (spec 6.4)")
        link = self._link(request)
        assert link is not None
        accept = SessionAccept(
            request.request_id,
            request.initiator_half << 16 | event.responder_half,
            Capability(request.capabilities & self.cfg.capabilities),
            self.cfg.max_record,
            self.cfg.credit,
            link,
            event.channels,
            (),
        )
        new = replace(state, phase=Phase.ACCEPTED, accept=accept)
        return Step(
            new,
            (
                CancelTimer("operator"),
                _discovery(self.cfg, state.peer, FrameType.SESSION_ACCEPT, accept),
                StartTimer("idle", now_ms + self.cfg.timers.accepted_idle_ms),
            ),
        )

    def _reject(
        self, state: SessionState, reason: int, retry_after_s: int, now_ms: int
    ) -> Step[SessionState]:
        assert state.request is not None
        reject = SessionReject(state.request.request_id, reason, retry_after_s)
        new = replace(state, phase=Phase.CLOSED, reject=reject)
        return Step(
            new,
            (
                CancelTimer("operator"),
                _discovery(self.cfg, state.peer, FrameType.SESSION_REJECT, reject),
                StartTimer("cache", now_ms + self.cfg.timers.accepted_idle_ms),  # spec 6.7
                Notify("declined", reason),
            ),
        )

    def _duplicate_request(self, state: SessionState, frame: Frame) -> bool:
        body = frame.body
        return (
            _from_peer(state, frame)
            and isinstance(body, SessionRequest)
            and state.request is not None
            and body.request_id == state.request.request_id
        )

    # ACCEPTED ----------------------------------------------------------

    def _accepted(self, state: SessionState, event: Event, now_ms: int) -> Step[SessionState]:
        if isinstance(event, TimerFired) and event.name == "idle":
            return Step(replace(state, phase=Phase.CLOSED), (*_cancel_all(), Notify("closed")))
        if isinstance(event, FrameTooLong):  # decision 0125: the caller is told by a short frame
            return self._reject(state, SessionRejectReason.RESOURCE_LIMIT, 0, now_ms)
        if isinstance(event, LocalDisconnect):
            # The caller may already count itself connected: tell it, as when
            # connected (decision 0071).
            return _start_disconnect(self.cfg, state, event.reason, responder=True)
        if not isinstance(event, FrameReceived):
            return Step(state)
        if self._duplicate_request(state, event.frame):  # spec 6.7, S02
            assert state.accept is not None
            accept = _discovery(self.cfg, state.peer, FrameType.SESSION_ACCEPT, state.accept)
            return Step(state, (accept,))
        if _in_session(state, event.frame, False):  # spec 6.6: the initiator confirmed
            heard = self._heard(replace(state, phase=Phase.CONNECTED), event.frame, now_ms)
            actions = (CancelTimer("idle"), Notify("connected"), *heard.actions)
            return Step(heard.state, actions)
        return Step(state)

    def _silence_ms(self, state: SessionState) -> int:
        t = self.cfg.timers
        return t.traffic_silence_ms if state.outstanding else t.silence_ms

    def _heard(self, state: SessionState, frame: Frame, now_ms: int) -> Step[SessionState]:
        """A valid initiator frame: the silence timer restarts (spec 8.2), a
        LINK_PROBE is answered (spec 8.1), and the frame goes on."""
        actions: list[Action] = [StartTimer("silence", now_ms + self._silence_ms(state))]
        body = frame.body
        if isinstance(body, LinkProbe):
            state, reply = _answer_probe(state, body, self.cfg.credit)
            actions.append(_session(state, True, FrameType.LINK_PROBE_REPLY, reply))
        actions.append(ToQsy(frame) if _is_qsy(frame) else Delivered(frame))
        return Step(state, tuple(actions))

    def _outstanding(
        self, state: SessionState, outstanding: bool, now_ms: int
    ) -> Step[SessionState]:
        new = replace(state, outstanding=outstanding)
        if state.phase is not Phase.CONNECTED or outstanding == state.outstanding:
            return Step(new)
        return Step(new, (StartTimer("silence", now_ms + self._silence_ms(new)),))

    # CONNECTED ---------------------------------------------------------

    def _connected(self, state: SessionState, event: Event, now_ms: int) -> Step[SessionState]:
        if isinstance(event, LinkLost) or (
            isinstance(event, TimerFired) and event.name == "silence"
        ):
            # Spec 8.2, 8.3: no initiator frame for the silence timeout. Stay
            # passive, keep state, listen.
            new = replace(state, phase=Phase.LINK_RECOVERY, since_ms=now_ms)
            deadline = now_ms + self.cfg.timers.passive_deadline_ms
            return Step(
                new, (CancelTimer("silence"), StartTimer("passive", deadline), Notify("link_lost"))
            )
        if isinstance(event, LocalDisconnect):
            return _start_disconnect(self.cfg, state, event.reason, responder=True)
        if isinstance(event, QsyStarted):
            new = replace(state, phase=Phase.QSY, qsy_id=event.transition_id)
            return Step(new, (CancelTimer("silence"),))
        if isinstance(event, ProbeNow):
            new = replace(state, probe_id=(state.probe_id + 1) & 0xFFFF)
            poll = LinkProbe(new.probe_id, 0, 0)
            return Step(new, (_session(new, True, FrameType.LINK_PROBE, poll, poll=True),))
        if isinstance(event, DuplicateReceived):
            return self._duplicate(state, event.frame)
        if not isinstance(event, FrameReceived):
            return Step(state)
        if self._resume_for_us(state, event.frame):
            return Step(state, (self._resume_ack(state),))
        if _in_session(state, event.frame, False):
            if _disconnect_received(state, event.frame):
                return _ack_disconnect(state, event.frame, responder=True)
            return self._heard(state, event.frame, now_ms)
        return Step(state)

    def _duplicate(self, state: SessionState, frame: Frame) -> Step[SessionState]:
        if _in_session(state, frame, False) and _is_qsy(frame):
            return Step(state, (ToQsy(frame, duplicate=True),))
        return _duplicate_probe(state, frame, responder=True)

    def _resume_for_us(self, state: SessionState, frame: Frame) -> bool:
        """Spec 8.3; spec 12.5: cause 1 only with the transaction this session entered."""
        body = frame.body
        if not (
            _from_peer(state, frame)
            and isinstance(body, Resume)
            and body.session_id == state.session_id
        ):
            return False
        if body.cause is ResumeCause.QSY_FAILURE:
            return state.qsy_id != 0 and body.transition_id == state.qsy_id
        return True

    # QSY ---------------------------------------------------------------

    def _qsy(self, state: SessionState, event: Event, now_ms: int) -> Step[SessionState]:
        if not (isinstance(event, QsyEnded) and event.transition_id == state.qsy_id):
            return _in_qsy(state, event, responder=True)
        if event.outcome is not QsyOutcome.CONNECTED:  # spec 12.5: wait passively
            new = replace(state, phase=Phase.LINK_RECOVERY, since_ms=now_ms)
            deadline = now_ms + self.cfg.timers.passive_deadline_ms
            return Step(new, (StartTimer("passive", deadline), Notify("link_lost")))
        if state.held_disconnect is not None:  # point 18: it goes out now
            reason = state.held_disconnect
            return _start_disconnect(self.cfg, replace(state, held_disconnect=None), reason, True)
        new = replace(state, phase=Phase.CONNECTED)
        return Step(new, (StartTimer("silence", now_ms + self._silence_ms(new)),))

    def _resume_ack(self, state: SessionState) -> SendFrame:
        assert state.session_id is not None
        body = ResumeAck(state.session_id, ResumeStatus.RESUMED, self.cfg.credit)
        return _discovery(self.cfg, state.peer, FrameType.RESUME_ACK, body)

    # LINK_RECOVERY -----------------------------------------------------

    def _recovery(self, state: SessionState, event: Event, now_ms: int) -> Step[SessionState]:
        if isinstance(event, TimerFired) and event.name == "passive":
            return _close(state, kind="unconfirmed_records")
        if isinstance(event, LocalDisconnect):  # abandon recovery (decision 0071)
            return _close(state, kind="unconfirmed_records")
        if not isinstance(event, FrameReceived):
            return Step(state)
        if self._resume_for_us(state, event.frame):
            new = replace(state, phase=Phase.CONNECTED)
            if state.held_disconnect is not None:  # decision 0101 point 18: through recovery
                reason, new = state.held_disconnect, replace(new, held_disconnect=None)
                step = _start_disconnect(self.cfg, new, reason, responder=True)
                ack = (CancelTimer("passive"), self._resume_ack(state), Notify("resumed"))
                return Step(step.state, (*ack, *step.actions))
            silence = StartTimer("silence", now_ms + self._silence_ms(new))
            actions = (CancelTimer("passive"), self._resume_ack(state), silence, Notify("resumed"))
            return Step(new, actions)
        frame = event.frame
        if _in_session(state, frame, False):
            if _disconnect_received(state, frame):  # 8.5 before 8.3: the peer is closing
                return _ack_disconnect(state, frame, responder=True)
            if not _shows_live_session(frame):
                return Step(state)  # identification, not a live session (decision 0073)
            heard = self._heard(replace(state, phase=Phase.CONNECTED), frame, now_ms)
            return Step(heard.state, (CancelTimer("passive"), Notify("resumed"), *heard.actions))
        return Step(state)

    # DISCONNECTING, CLOSED --------------------------------------------

    def _disconnecting(self, state: SessionState, event: Event, now_ms: int) -> Step[SessionState]:
        return _disconnecting(self.cfg, state, event, responder=True)

    def _closed(self, state: SessionState, event: Event, now_ms: int) -> Step[SessionState]:
        # A rejected request stays cached for the request-cache time (spec 6.7).
        if state.reject is None:
            return _closed_session(state, event, responder=True)
        if isinstance(event, TimerFired) and event.name == "cache":
            return Step(replace(state, reject=None))
        if isinstance(event, FrameReceived) and self._duplicate_request(state, event.frame):
            return Step(
                state, (_discovery(self.cfg, state.peer, FrameType.SESSION_REJECT, state.reject),)
            )
        return Step(state)


# --------------------------------------------------------- shared Phase.QSY


def _in_qsy(state: SessionState, event: Event, responder: bool) -> Step[SessionState]:
    """Phase.QSY (decision 0101 points 10 and 18): the peer's frames and duplicates go
    to the QSY machine, except DISCONNECT, which closes at once with DISCONNECT_ACK;
    a local disconnect waits until the transaction ends. Liveness is the QSY
    machine's meanwhile."""
    if isinstance(event, LocalDisconnect):
        return Step(replace(state, held_disconnect=event.reason))
    if not isinstance(event, FrameReceived | DuplicateReceived):
        return Step(state)
    frame = event.frame
    if not _in_session(state, frame, not responder):
        return Step(state)
    if isinstance(event, DuplicateReceived):
        return Step(state, (ToQsy(frame, duplicate=True),))
    if _disconnect_received(state, frame):
        return _ack_disconnect(state, frame, responder)
    return Step(state, (ToQsy(frame),))


# ------------------------------------------------- shared disconnect logic


def _start_disconnect(
    cfg: StationConfig, state: SessionState, reason: int, responder: bool
) -> Step[SessionState]:
    new = replace(state, phase=Phase.DISCONNECTING, attempts=0, disconnect_reason=reason)
    send = _session(new, responder, FrameType.DISCONNECT, Disconnect(reason, cfg.callsign))
    return Step(
        new, (*_cancel_all(), send, StartBackoff("disconnect", cfg.timers.disconnect_wait_ms, 0))
    )


def _disconnecting(
    cfg: StationConfig, state: SessionState, event: Event, responder: bool
) -> Step[SessionState]:
    if isinstance(event, TimerFired) and event.name == "disconnect":
        if state.attempts >= cfg.timers.disconnect_retries:
            return _close(state)  # spec 8.5: closes regardless
        new = replace(state, attempts=state.attempts + 1)
        send = _session(
            new, responder, FrameType.DISCONNECT, Disconnect(state.disconnect_reason, cfg.callsign)
        )
        return Step(new, (send, StartBackoff("disconnect", cfg.timers.disconnect_wait_ms, 0)))
    if isinstance(event, FrameReceived) and _in_session(state, event.frame, not responder):
        if isinstance(event.frame.body, DisconnectAck):
            return _close(state)
        if _disconnect_received(state, event.frame):  # both sides disconnecting
            return _ack_disconnect(state, event.frame, responder)
    return Step(state)


PROBE_REPLIES_KEPT = 8  # replies kept per session for duplicate probes


def _answer_probe(
    state: SessionState, probe: LinkProbe, credit: int
) -> tuple[SessionState, LinkProbeReply]:
    """The reply to the peer's probe, kept with the last few for their duplicates."""
    reply = LinkProbeReply(probe.probe_id, probe.transition_id, 0, None, credit)
    kept = tuple(r for r in state.probe_replies if r.probe_id != probe.probe_id)
    return replace(state, probe_replies=(*kept, reply)[-PROBE_REPLIES_KEPT:]), reply


def _probe_ended(state: SessionState, frame: Frame | None) -> bool:
    """Whether ``frame`` is the probe whose job the initiator waits for."""
    body = None if frame is None else frame.body
    return isinstance(body, LinkProbe) and body.probe_id == state.probe_queued


def _duplicate_probe(state: SessionState, frame: Frame, responder: bool) -> Step[SessionState]:
    """Spec 8.1, 9.3: a duplicate LINK_PROBE gets the reply its probe got, even an
    older one; nothing else answers or moves a timer (decision 0076)."""
    body = frame.body
    if not (_in_session(state, frame, not responder) and isinstance(body, LinkProbe)):
        return Step(state)
    for reply in state.probe_replies:
        if (reply.probe_id, reply.transition_id) == (body.probe_id, body.transition_id):
            return Step(state, (_session(state, responder, FrameType.LINK_PROBE_REPLY, reply),))
    return Step(state)


def _awaited(state: SessionState, reply: LinkProbeReply) -> bool:
    """Whether a reply answers one of the initiator's probes still unanswered: the
    last ``probes_unanswered`` probe IDs, or the newest one (spec 8.1)."""
    waiting = max(state.probes_unanswered, 1)
    recent = {(state.probe_id - i) & 0xFFFF for i in range(waiting)}
    return reply.probe_id in recent


def _closed_session(state: SessionState, event: Event, responder: bool) -> Step[SessionState]:
    """Spec 8.5, 9.3: a repeated DISCONNECT is acknowledged again after closing,
    whether the anti-replay window saw it before (a link-layer repeat, delivered as
    DuplicateReceived) or not (a new copy) (decision 0076)."""
    if (
        state.session_id is not None
        and isinstance(event, FrameReceived | DuplicateReceived)
        and _in_session(state, event.frame, not responder)
        and _disconnect_received(state, event.frame)
    ):
        body = event.frame.body
        assert isinstance(body, Disconnect)
        return Step(
            state,
            (_session(state, responder, FrameType.DISCONNECT_ACK, DisconnectAck(body.reason)),),
        )
    return Step(state)


def _ignore(state: SessionState, event: Event, now_ms: int) -> Step[SessionState]:
    return Step(state)


def _ack_disconnect(state: SessionState, frame: Frame, responder: bool) -> Step[SessionState]:
    body = frame.body
    assert isinstance(body, Disconnect)
    ack = _session(state, responder, FrameType.DISCONNECT_ACK, DisconnectAck(body.reason))
    return _close(state, ack, kind="disconnected", reason=body.reason)


# ------------------------------------------------ RESUME for unknown sessions

UNKNOWN_SESSION_INTERVAL_MS = 10_000  # spec 9.2: at most one answer per 10 s per source


@dataclass(frozen=True, slots=True)
class UnknownResumeState:
    answered_ms: Mapping[str, int] = field(default_factory=lambda: MappingProxyType({}))


@dataclass(frozen=True, slots=True)
class UnknownResume:
    """Station level (spec 8.3, 9.2): a RESUME for a Session ID this station does
    not hold, for example after a restart, is answered with RESUME_ACK status 1,
    so the initiator starts a new session at once instead of exhausting its
    recovery budget. At most one answer per source per 10 s."""

    callsign: str
    interval_ms: int = UNKNOWN_SESSION_INTERVAL_MS

    def handle(
        self,
        state: UnknownResumeState,
        frame: Frame,
        now_ms: int,
        open_sessions: Collection[int],
    ) -> Step[UnknownResumeState]:
        h, body = frame.header, frame.body
        if not isinstance(h, DiscoveryHeader) or not isinstance(body, Resume):
            return Step(state)
        if h.destination != self.callsign or body.session_id in open_sessions:
            return Step(state)
        recent = {s: t for s, t in state.answered_ms.items() if now_ms - t < self.interval_ms}
        if h.source in recent:
            return Step(UnknownResumeState(MappingProxyType(recent)))
        recent[h.source] = now_ms
        ack = ResumeAck(body.session_id, ResumeStatus.UNKNOWN_SESSION, 0)
        send = SendFrame(
            Frame(DiscoveryHeader(FrameType.RESUME_ACK, 0, self.callsign, h.source), ack)
        )
        return Step(UnknownResumeState(MappingProxyType(recent)), (send,))
