# SPDX-License-Identifier: AGPL-3.0-or-later
"""The station runtime: runs the pure machines together (Guide 6.3; T3.6).

``StationRuntime`` is the action executor and router of one station. It owns
everything the machines leave to the runtime:

- received frames: envelope checks, discovery anti-replay per source,
  session lookup (an unknown Session ID is discarded, A05), DIR, per-session
  anti-replay, body checks, then the event for every machine concerned;
- sent frames: sequence numbers stamped from each sequence space (the
  discovery space from a random value, a session's from 0, spec 4.4), the
  start-up silence for discovery
  frames, and one transmit queue for the whole station;
- timers: each machine owns its timers by name, and cancelling one never
  touches another machine's; backoff jitter comes from the seeded random;
- session lifecycles: channels, ERROR and identification machines follow a
  session from CONNECTED to CLOSED, and a closing session's last frames, the
  final CALLSIGN_ID included, are queued before its state is dropped;
- the station's frequency (decisions 0101, 0103): a QSY machine per session
  where QSY was negotiated and the station has QSY settings, one retune at a
  time through the port, silence while it settles, and the return to the
  discovery frequency once no session is left on a working frequency.

It is synchronous. Events are queued and handled one at a time in arrival
order, so no machine is ever re-entered. Time comes from the station's clock
and timers from an injected scheduler, so the simulator runs it in virtual
time; the radio is reached through a ``RadioPort``, which keys the
transmitter only through the transmit controller.
"""

from __future__ import annotations

import enum
import itertools
import random
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, NamedTuple, Protocol

from pyrsos.codec import (
    DecodeAction,
    DecodeContext,
    DecodeError,
    DiscoveryHeader,
    Frame,
    ProfileRef,
    SessionHeader,
    decode_body,
    decode_envelope,
    encode_frame,
)
from pyrsos.codec.clock import Clock
from pyrsos.codec.frames import (
    Beacon,
    Body,
    ChannelClose,
    ChannelOpen,
    ChannelRequest,
    Datagram,
    LinkProbe,
    LinkProbeReply,
    QsyCandidate,
    QsyCommit,
    QsyPropose,
    RecordAck,
    RecordCancel,
    RecordFragment,
    RecordSingle,
    Resume,
    ResumeAck,
    SessionAccept,
    SessionReject,
    SessionRequest,
)
from pyrsos.codec.registry import Capability, FrameType
from pyrsos.codec.tlv import MaidenheadLocator, Tlv
from pyrsos.link_api import AdapterCapabilities, LinkFrame
from pyrsos.recent import LINES, OUTCOMES, RECEIVED, Recent
from pyrsos.state import (
    Abandon,
    AcceptRequest,
    Access,
    AccessState,
    Acknowledge,
    AppAnswer,
    AppSupport,
    BeaconConfig,
    BeaconScheduler,
    BeaconsOff,
    BeaconsOn,
    BeaconState,
    BecomeResponder,
    CallsignSent,
    CancelRecord,
    CancelTimer,
    ChannelAccess,
    ChannelBusy,
    ChannelClosed,
    ChannelConfig,
    ChannelGone,
    ChannelQuiet,
    Channels,
    ChannelShared,
    ChannelsState,
    ChannelUnknown,
    ChannelUp,
    CloseChannel,
    Connect,
    DatagramConfig,
    DatagramReceived,
    DatagramRefused,
    Datagrams,
    DatagramState,
    Decided,
    DeclineRequest,
    DuplicateReceived,
    ErrorReporter,
    ErrorState,
    Event,
    FrameNotSent,
    FrameReceived,
    FrameSent,
    FrameTooLong,
    Identification,
    IdentificationConfig,
    IdentificationState,
    Initiator,
    LinkLost,
    LinkPaused,
    LinkResumed,
    LocalDisconnect,
    LocalLeave,
    MoveRequested,
    Notify,
    Offence,
    OpenChannel,
    Phase,
    PollPeer,
    PresenceTable,
    ProbeNow,
    Proposed,
    QsyBegins,
    QsyConfig,
    QsyEnded,
    QsyFinished,
    QsyInitiator,
    QsyOutcome,
    QsyPhase,
    QsyResponder,
    QsyStarted,
    QsyState,
    QsyWanted,
    Quiesce,
    Quiesced,
    RaiseError,
    ReceiverConfig,
    ReceiverState,
    RecordComplete,
    RecordDone,
    RecordReceiver,
    RecordRefused,
    RecordSender,
    RecordWithdrawn,
    RequestRobustMode,
    Resend,
    Responder,
    Retune,
    RetuneDone,
    SendDatagram,
    SenderConfig,
    SenderState,
    SendFrame,
    SendRecord,
    Sent,
    SessionDown,
    SessionEnding,
    SessionState,
    SessionUp,
    SetupChannels,
    StartBackoff,
    StartQsy,
    StartTimer,
    StartupSilence,
    StationConfig,
    StationsHeard,
    StationStarted,
    TimerFired,
    ToQsy,
    UnknownResume,
    UnknownResumeState,
    WantToSend,
    WithdrawControl,
    WithdrawQueued,
    answer_to,
)
from pyrsos.state.records import ACK_INITIAL_MS
from pyrsos.transport.antireplay import DiscoveryReplay, ReplayWindow, Verdict
from pyrsos.transport.halves import HalfHistory, StoreUnavailable
from pyrsos.transport.scheduler import Flow, Lane, Quality, Queued, TxQueue
from pyrsos.transport.sequence import SEQUENCE_SPACE, DiscoverySequence

CLOSED_LINGER_MS = 120_000  # a closed session answers duplicates this long (spec 9.3)
RETRY_BUSY_MS = 1_000  # wait before trying the radio again after a refusal
# After a POLL the station gives the peer the floor (spec A.4: the answer comes
# within 1 s after the 300 ms guard), so it does not transmit over the answer it
# asked for (decision 0038): this long, and a robust burst.
POLL_ANSWER_MS = 1_500
TURNAROUND_GUARD_MS = 300
# Decision 0107: the channel counts as shared while other stations' decoded frames
# took at least SHARED_FRACTION of the last SHARED_WINDOW_MS (airtime at the robust
# mode, an upper bound).
SHARED_WINDOW_MS = 300_000
SHARED_FRACTION = 0.01

# Frames that only answer something the other station received from us: a
# RECORD_ACK and a LINK_PROBE_REPLY (spec 7.4, 8.1). Receiving one is two-way
# contact (decision 0069).
ANSWERS = frozenset({FrameType.RECORD_ACK, FrameType.LINK_PROBE_REPLY})

# Phases in which a session's own frames wait (spec 8.3; decision 0071). In
# Phase.QSY only the QSY transaction's frames go out (decision 0101 point 10).
HELD_PHASES = frozenset({Phase.LINK_RECOVERY, Phase.QSY})
RECOVERY_FRAMES = frozenset({FrameType.RESUME, FrameType.RESUME_ACK})
# What may leave the robust mode (spec 11.2).
DATA_FRAMES = frozenset({FrameType.RECORD_SINGLE, FrameType.RECORD_FRAGMENT, FrameType.DATAGRAM})
# Frames of an established session that may share a burst (decision 0115).
SHARED_BURST_FRAMES = frozenset(
    {
        FrameType.LINK_PROBE,
        FrameType.LINK_PROBE_REPLY,
        FrameType.CALLSIGN_ID,
        FrameType.RECORD_SINGLE,
        FrameType.RECORD_FRAGMENT,
        FrameType.RECORD_ACK,
        FrameType.RECORD_CANCEL,
        FrameType.DATAGRAM,
    }
)
QSY_FRAMES = frozenset(
    {
        FrameType.QSY_PROPOSE,
        FrameType.QSY_ACCEPT,
        FrameType.QSY_REJECT,
        FrameType.QSY_COMMIT,
        FrameType.QSY_COMMIT_ACK,
    }
)

# A Request ID stays reserved toward its peer while its session lives and this long
# after it closes: twice the time a responder keeps a closed transaction to answer
# its duplicates (spec 6.3, 6.7, 9.3; decision 0075).
REQUEST_ID_REUSE_MS = 2 * 120_000


class SessionsUnavailable(Exception):
    """No session can be opened now: the Session ID half history is missing or
    cannot be written (spec 4.2)."""

    def __init__(self, retry_after_s: int) -> None:
        super().__init__(f"sessions unavailable, retry after {retry_after_s} s")
        self.retry_after_s = retry_after_s


@dataclass(frozen=True, slots=True)
class ReceivedRecord:
    """A complete record handed to the channel's application (spec 7.5)."""

    session: int  # runtime session key, for answer_record
    peer: str
    channel: int
    app: ProfileRef
    record_id: int
    data: bytes


@dataclass(frozen=True, slots=True)
class ReceivedDatagram:
    """A datagram for the channel's application (spec 7.8); nothing answers it."""

    session: int
    peer: str
    channel: int
    app: ProfileRef
    payload: bytes


@dataclass(frozen=True, slots=True)
class RecordResult:
    """A sent record's final outcome, for the application that sent it (spec
    7.4 to 7.6): "accepted", "rejected" with the receiver's reason, "delivery
    unknown" or "not sent" (decision 0033)."""

    session: int
    channel: int
    record_id: int
    outcome: str
    reason: int | None = None


@dataclass(frozen=True, slots=True)
class RecordProgress:
    """How many of the parts of a sent record the peer has said that it holds."""

    session: int
    channel: int
    record_id: int
    held: int
    parts: int


@dataclass(frozen=True, slots=True)
class ChannelLink:
    """An open channel of a connected session, as an application sees it."""

    session: int
    peer: str
    channel: int
    app: ProfileRef
    peer_params: tuple[tuple[int, bytes], ...]  # the peer's parameter TLVs (spec 6.4)


@dataclass(frozen=True, slots=True)
class ChannelChange:
    """What became of a channel of an application: "open", "refused" or "closed". A refusal
    carries the peer's status (spec 7.1), or None if no answer came. A channel that ends with
    its session is not reported: the session is."""

    session: int
    peer: str
    channel: int
    app: ProfileRef
    state: str
    status: int | None = None


@dataclass(frozen=True, slots=True)
class Answer:
    """The application's decision. ACCEPTED means the application took
    responsibility, durably where its profile requires (Pyrsos-IM does); it
    never means that a person read anything."""

    accepted: bool
    reason: int | None = None  # for a rejection: an application reason, 0x10-0x3F


# A handler answers at once, or returns None and calls answer_record later; with
# no answer within the application timeout the record ends REJECTED 0x84.
RecordHandler = Callable[[ReceivedRecord], Answer | None]


class Scheduler(Protocol):
    """Runs ``action`` at true time ``at_ms`` (the simulator, or the event loop)."""

    @property
    def now_ms(self) -> int: ...

    def schedule(self, at_ms: int, action: Callable[[], None]) -> None: ...


class RadioPort(Protocol):
    """One burst at a time to the modem, keyed through the transmit controller.

    ``transmit`` returns None once the burst is keyed and handed to the adapter,
    or the controller's refusal and the time to try again (None: after a short
    wait). The port calls ``StationRuntime.transmitted`` when the burst ends, or
    ``StationRuntime.not_keyed`` when it took one and could not key it after all, and
    ``StationRuntime.receive`` for every frame heard."""

    def transmit(
        self, frames: tuple[bytes, ...], robust: bool
    ) -> tuple[str, int | None] | None: ...

    def fits(self, frames: tuple[bytes, ...], robust: bool) -> bool:
        """Whether one burst can carry ``frames`` now (spec 11.1)."""
        ...

    @property
    def channel_sensing(self) -> bool:
        """Whether the adapter declares a busy detector (spec 3.5 item 6)."""
        ...

    def on_air_ms(self, frame: bytes, robust: bool) -> int:
        """From handing ``frame`` to the radio to its TX completion, as the link
        profile times it: a COMMIT names its instant from there (spec 12.3)."""
        ...

    def burst_ms(self, frames: tuple[bytes, ...], robust: bool) -> int:
        """The same for a burst of several frames, in the mode of the moment."""
        ...

    def retune(self, dial_hz: int) -> None:
        """Moves the radio to ``dial_hz``; the port calls ``StationRuntime.retuned``
        once it has settled there, or failed (decision 0101 point 7). Only a
        station with QSY settings asks (decision 0103)."""
        ...


class Priority(enum.IntEnum):
    """Spec 7.9 priority classes for application channels."""

    INTERACTIVE = 1
    NORMAL = 2
    BULK = 3


@dataclass(frozen=True, slots=True)
class BeaconProgress:
    """The station's own beacons, as the operator sees them (decision 0148)."""

    on: bool
    waiting: bool  # one is due and waits for the channel, or for the station to go on
    next_ms: int | None  # until the next is planned; None: they are off, or not started
    missed: bool = False  # the last one was not sent, as when the channel stayed busy


@dataclass(frozen=True, slots=True)
class RuntimeConfig:
    station: StationConfig
    apps: tuple[AppSupport, ...] = ()
    beacon: BeaconConfig | None = None  # None: never beacon
    beacons_on: bool = False  # Guide 4: off until the operator turns them on
    auto_accept: bool = False  # Guide 4: off by default; the operator decides
    context: DecodeContext = field(default_factory=lambda: DecodeContext(256, 128))
    anti_replay_window: int = 64
    identification: bool = True  # CALLSIGN_ID in sessions (spec 8.4)
    identification_interval_ms: int = 600_000
    max_sessions: int = 4  # more open sessions than this: SESSION_REJECT reason 1 (spec 6.5)
    # Spec 7.9: each channel's class comes from its application profile; normal if unset.
    priorities: Mapping[ProfileRef, Priority] = field(default_factory=dict)
    frames_per_burst: int = 8  # the link profile's, as the adapter declares it
    robust_burst_ms: int = 2_500  # the same: the longest in the robust mode
    ack_initial_ms: int = ACK_INITIAL_MS  # the same: before a round trip was measured
    fragment_max: int | None = None  # the same: what a new record is cut into; None: the MTU
    # QSY settings (decisions 0100 to 0103); None: the station never offers QSY. The
    # gateway sets none until RF trials (decision 0101 point 2).
    qsy: QsyConfig | None = None

    def __post_init__(self) -> None:
        if not 1 <= self.frames_per_burst <= 255:
            raise ValueError(f"frames per burst {self.frames_per_burst} is not 1 to 255")
        if self.station.capabilities & Capability.QSY and self.qsy is None:
            raise ValueError("the QSY capability is offered without QSY settings")

    @property
    def poll_floor_ms(self) -> int:
        """How long the peer has the floor after a POLL."""
        return POLL_ANSWER_MS + self.robust_burst_ms

    def for_adapter(self, capabilities: AdapterCapabilities) -> RuntimeConfig:
        """This configuration with the link profile's sizes, as the adapter declares
        them: the session MTU, the discovery maximum, the frames of a burst, the
        initial record ACK timeout, the size of a fragment, and the airtime of a robust
        burst, with which the QSY transition delay and the floor after a POLL are
        reckoned."""
        qsy = self.qsy
        if qsy is not None:
            qsy = replace(qsy, commit_airtime_ms=capabilities.robust_burst_ms)
        return replace(
            self,
            context=DecodeContext(capabilities.mtu, capabilities.discovery_max),
            frames_per_burst=capabilities.frames_per_burst,
            robust_burst_ms=capabilities.robust_burst_ms,
            ack_initial_ms=capabilities.ack_initial_ms,
            fragment_max=capabilities.fragment_max,
            qsy=qsy,
        )


class CallProgress(NamedTuple):
    """A call that nobody has answered yet."""

    attempt: int  # the transmission under way, or the last one: 1 is the first
    attempts: int  # how many there will be
    left_ms: int  # until the next one is due, or after the last until the call is given up
    waits: bool  # it is not sent yet: the channel is not free, or the station may not send


@dataclass
class Session:
    """Everything the runtime holds for one session attempt."""

    key: int  # runtime-local identity
    machine: Initiator | Responder
    state: SessionState
    responder: bool
    window: ReplayWindow
    next_sequence: int
    channels: ChannelsState | None = None
    channels_machine: Channels | None = None
    errors: ErrorState | None = None
    records: SenderState | None = None
    records_machine: RecordSender | None = None
    receiver: ReceiverState | None = None
    receiver_machine: RecordReceiver | None = None
    datagrams: DatagramState | None = None
    datagrams_machine: Datagrams | None = None
    errors_machine: ErrorReporter | None = None
    identity: IdentificationState = field(default_factory=IdentificationState)
    up: bool = False
    auto_accept: bool = False  # a responder: accept without asking the operator
    qsy: QsyState | None = None
    qsy_machine: QsyInitiator | QsyResponder | None = None
    move_to: tuple[QsyCandidate, ...] = ()  # the operator's candidates for a move
    quiescing: int | None = None  # the transaction quiescing: no new records start
    left: bool = False  # ended by ``leave``: it sends nothing of its own any more

    @property
    def peer(self) -> str:
        return self.state.peer

    @property
    def session_id(self) -> int | None:
        return self.state.session_id


class StationRuntime:
    def __init__(
        self,
        config: RuntimeConfig,
        clock: Clock,
        scheduler: Scheduler,
        port: RadioPort,
        rng: random.Random,
        halves: HalfHistory | None = None,
        sequence: DiscoverySequence | None = None,
    ) -> None:
        self.cfg = config
        self.clock = clock
        self.scheduler = scheduler
        self.port = port
        self.rng = rng
        self.callsign = config.station.callsign
        # (time, session key, note)
        self.notes: list[tuple[int, int | None, Notify]] = Recent(LINES)
        # runtime decisions, for operators and tests
        self.log: list[tuple[int, str]] = Recent(LINES)
        self.sessions: dict[int, Session] = {}
        # (time, key, Session ID)
        self.closed: list[tuple[int, int, int | None]] = Recent(OUTCOMES)
        # (time, key, RecordDone/Refused)
        self.record_results: list[tuple[int, int, Any]] = Recent(OUTCOMES)
        # (time, key, RecordComplete)
        self.received_records: list[tuple[int, int, Any]] = Recent(RECEIVED)
        # (time, key, RecordWithdrawn)
        self.withdrawn_records: list[tuple[int, int, Any]] = Recent(OUTCOMES)
        self._refused = 0  # records and datagrams that could not start, so far
        self.apps = config.apps  # those served now: ``serve`` and ``withdraw`` change them
        self._applications: dict[ProfileRef, RecordHandler] = {}
        self._result_listeners: list[Callable[[RecordResult], None]] = []
        self._note_listeners: list[Callable[[int | None, str], None]] = []
        self._channel_listeners: list[Callable[[ChannelChange], None]] = []
        self._station_listeners: list[Callable[[str, str, bool], None]] = []
        self._beacon_listeners: list[Callable[[], None]] = []
        self._air_listeners: list[Callable[[int | None, ProfileRef, int], None]] = []
        self._progress_listeners: list[Callable[[RecordProgress], None]] = []
        self._held: set[ProfileRef] = set()  # applications whose data does not go out now
        self._rx_measure: tuple[float | None, int | None, int | None] | None = None
        self._link_by_peer: dict[str, tuple[int, float | None, int | None]] = {}
        self._robust_sessions: set[int] = set()  # told to fall back to the robust mode
        # (peer, Request ID) -> reserved until; None while its session lives (0075)
        self._request_ids: dict[tuple[str, int], int | None] = {}
        self._datagram_handlers: dict[ProfileRef, Callable[[ReceivedDatagram], None]] = {}
        # (time, key, DatagramReceived)
        self.received_datagrams: list[tuple[int, int, Any]] = Recent(RECEIVED)
        self.presence = PresenceTable()
        self._discovery_replay = DiscoveryReplay(config.anti_replay_window)
        self._discovery_sequence = DiscoverySequence(rng) if sequence is None else sequence
        self._unknown = UnknownResumeState()
        self._beacon_machine = self._beacons(config.beacon) if config.beacon else None
        self._beacon = BeaconState()
        self._beacon_due: int | None = None  # when the next one is planned, by the scheduler
        self._ident = Identification(
            IdentificationConfig(self.callsign, config.identification_interval_ms)
        )
        self._silence: StartupSilence | None = None
        self._events: deque[tuple[Any, Event]] = deque()
        self._draining = False
        self._timers: dict[tuple[Any, str], int] = {}  # those that still count, by number
        self._timer_numbers = itertools.count()
        self._call_due: dict[int, int] = {}  # session -> when its call is repeated or given up
        self._tx = TxQueue(quantum=config.context.mtu)  # the scheduler (decision 0044)
        self._first: int | None = None  # the call the operator sends himself, by its session
        self._transmitting = False
        self._in_flight: tuple[Frame, ...] = ()  # handed to the radio, not yet completed
        # Of that burst, by session and application.
        self._shares: dict[tuple[int | None, ProfileRef], float] = {}
        self._retry_scheduled = False
        self._floor_until = 0  # station clock: the peer has the floor until then
        self._access = ChannelAccess(sensing=port.channel_sensing)
        self._access_state = AccessState()
        self._external: deque[tuple[int, int]] = deque()  # (heard at, airtime) of others' frames
        self._next_key = 1
        # The station's frequency (decision 0103): where the radio is, the retune
        # under way (its owner, transition ID and dial), one waiting for a burst to
        # end, and whether a failed return left the station silent (0101 point 7).
        # Whether the station goes by itself where its checks pass (decision 0170).
        self.moves_by_itself = True
        self.dial_hz: int | None = None if config.qsy is None else config.qsy.discovery_hz
        self._tuning: tuple[Any, int, int] | None = None
        self._tune_waiting: tuple[Any, int, int] | None = None
        self.stranded = False
        # spec 4.2: halves used within the horizon, kept across restarts when a
        # store is given (decision 0050)
        # Spec 4.2: a runtime always says where its Session ID halves are kept. With
        # no history given it cannot know what it used before, so it waits out the
        # horizon before any session (decision 0080).
        self.halves = halves if halves is not None else HalfHistory(clock.monotonic_ms, clock.utc_s)

    # ============================================================ public

    def now(self) -> int:
        return self.clock.monotonic_ms()

    def start(self) -> None:
        """The station comes up, and is silent at first unless it goes on with the
        numbers of its last run (spec 4.4)."""
        if not self._discovery_sequence.goes_on:
            self._silence = StartupSilence(self.now())
        if self._beacon_machine is not None:
            self._post(("beacon",), StationStarted())
            if self.cfg.beacons_on:
                self._post(("beacon",), BeaconsOn())
        self._drain()

    def connect(self, peer: str, apps: tuple[ProfileRef, ...] = ()) -> int:
        """Starts a session attempt with ``peer``; returns its runtime key.
        Raises SessionsUnavailable while the half history is missing (4.2)."""
        if self.halves.blocked():
            raise SessionsUnavailable(self.halves.blocked_for_s())
        request_id = self._new_request_id(peer)  # drawn before the half, as always
        half = self._fresh_half(peer, initiator=True)
        session = self._new_session(Initiator(self.cfg.station), responder=False)
        self._request_ids[(peer, request_id)] = None  # reserved while the session lives
        channels = tuple(ChannelRequest(app, self._own_params(app)) for app in apps)
        connect = Connect(
            peer,
            request_id,
            half,
            self.cfg.station.link_profiles,
            channels,
        )
        self._post(("session", session.key), connect)
        self._drain()
        return session.key

    def disconnect(self, key: int, reason: int = 1) -> None:
        self._post(("session", key), LocalDisconnect(reason))
        if self.asked(key):  # an operator who ends the session does not move with it
            self._post(("qsy", key), Decided(None))
        self._drain()

    def leave(self, key: int) -> None:
        """Ends session ``key`` at once without sending anything, for an operator who
        goes to another frequency, where the peer is not (decision 0128). Its records
        that were not confirmed are reported as when a link is lost. The peer finds
        out by its own timers."""
        session = self.sessions.get(key)
        if session is None or session.state.phase is Phase.CLOSED:
            return
        session.left = True
        self._tx.remove_where(lambda e: e.key == key)
        self._post(("session", key), LocalLeave())
        self._drain()

    def move(self, key: int, candidates: tuple[QsyCandidate, ...]) -> None:
        """The operator asks to move session ``key`` to one of ``candidates`` (spec
        12; decision 0101). The outcome follows in the session's notes."""
        session = self.sessions.get(key)
        if session is None or session.qsy_machine is None:
            self.log.append((self.now(), "move refused: no QSY for this session"))
            return
        session.move_to = candidates
        self._post(("session", key), QsyWanted())
        self._drain()

    @property
    def moving(self) -> bool:
        """A QSY transaction is under way, from the operator's request or the peer's
        proposal until the station is on one frequency again. Holding the station back
        or moving its dial would break it. While the operator is asked about a proposal
        nothing has been agreed yet."""
        return self._silent_for_move() or any(
            s.qsy is not None and s.qsy.phase not in (QsyPhase.IDLE, QsyPhase.ASKING)
            for s in self.sessions.values()
        )

    def asked(self, key: int) -> tuple[QsyCandidate, ...]:
        """Where the peer of session ``key`` asks the operator to move with it, best
        first; none when it does not ask, or he has answered (decision 0170)."""
        session = self.sessions.get(key)
        qsy = None if session is None else session.qsy
        if qsy is None or qsy.phase is not QsyPhase.ASKING or qsy.answer is not None:
            return ()
        return qsy.candidates

    def answer_move(self, key: int, index: int | None) -> None:
        """The operator goes to that candidate of ``asked``, or stays, None."""
        self._post(("qsy", key), Decided(index))
        self._drain()

    def link_changed(self, capabilities: AdapterCapabilities) -> None:
        """The link carries bursts of another length from now on, since the channel
        permits other modes (decision 0137). The sizes a session agreed on do not
        change; what it reckoned with at its start it keeps."""
        self.cfg = self.cfg.for_adapter(capabilities)
        if self.cfg.beacon is not None:
            self._beacon_machine = self._beacons(self.cfg.beacon)

    def calls_on(self, dial_hz: int) -> None:
        """The operator had the station call and listen on ``dial_hz``, or brought the
        radio back there, and the radio is there now (decision 0133). A station that was
        silent after a failed return goes on."""
        if self.cfg.qsy is None:
            return
        self.cfg = replace(self.cfg, qsy=replace(self.cfg.qsy, discovery_hz=dial_hz))
        self.dial_hz, self.stranded = dial_hz, False
        if self._tuning is not None and self._tuning[2] != dial_hz:
            self._tuning = None  # overtaken by the operator
        self._drain()

    def retuned(self, ok: bool) -> None:
        """The port: the retune it was asked for has settled, or failed."""
        tuning, self._tuning = self._tuning, None
        if tuning is None:
            return
        owner, transition_id, dial_hz = tuning
        if ok:
            self.dial_hz = dial_hz
        self.log.append((self.now(), f"retuned to {dial_hz}" if ok else "retune failed"))
        if owner is not None:
            self._post(owner, RetuneDone(transition_id, ok))
        elif not ok:  # the return after a session closed (decision 0101 point 19)
            self._strand()
        self._drain()
        self._frequency_check()

    def answer_calls(self, by_itself: bool) -> None:
        """Whether the station accepts the calls that come from now on without asking the
        operator (decision 0139)."""
        self.cfg = replace(self.cfg, auto_accept=by_itself)

    def send_beacons(self, on: bool, not_before_ms: int = 0) -> None:
        """The operator turns the station's beacons on or off (decision 0148). Off, one
        that still waits for the channel does not go out either. ``not_before_ms``, on this
        station's clock, holds the first one back."""
        if self._beacon_machine is None:
            raise ValueError("this station has no beacon")
        if not on:
            self._withdraw_beacon()
        self._post(("beacon",), BeaconsOn(not_before_ms) if on else BeaconsOff())
        self._drain()

    def say_place(self, locator: str | None) -> None:
        """The station's beacons say from now on that it is at ``locator``, or nothing."""
        beacon = self.cfg.beacon
        if beacon is None:
            raise ValueError("this station has no beacon")
        others = tuple(tlv for tlv in beacon.tlvs if not isinstance(tlv, MaidenheadLocator))
        said = () if locator is None else (MaidenheadLocator(locator),)
        beacon = replace(beacon, tlvs=(*others, *said))
        self.cfg = replace(self.cfg, beacon=beacon)
        self._beacon_machine = self._beacons(beacon)

    @property
    def beacons(self) -> BeaconProgress:
        now, due = self.scheduler.now_ms, self._beacon_due
        on = self._beacon.enabled
        return BeaconProgress(
            on,
            any(isinstance(e.frame.body, Beacon) for e in self._tx),
            None if not on or due is None else max(0, due - now),
            on and self._beacon.missed,
        )

    def _withdraw_beacon(self) -> None:
        self._tx.remove_where(lambda e: isinstance(e.frame.body, Beacon))

    def decide(self, key: int, accept: bool, reason: int = 4) -> None:
        """The operator's answer to a pending request (Guide 4: no auto-accept)."""
        session = self.sessions.get(key)
        if session is None or session.state.phase is not Phase.REQUEST_RECEIVED:
            return
        event: Event = DeclineRequest(reason)
        if accept:
            try:
                event = self._acceptance(session)
            except SessionsUnavailable as e:
                event = DeclineRequest(1, min(0xFFFF, e.retry_after_s))
        self._post(("session", key), event)
        self._drain()

    def calling(self, key: int) -> CallProgress | None:
        """How the call of this station in session ``key`` goes; None once it is over."""
        session = self.sessions.get(key)
        if session is None or session.responder or session.state.phase is not Phase.REQUEST_SENT:
            return None
        return CallProgress(
            session.state.attempts + 1,
            self.cfg.station.timers.request_retries + 1,
            max(0, self._call_due[key] - self.scheduler.now_ms),
            any(e.key == key for e in self._tx),
        )

    def session_for(self, session_id: int) -> Session | None:
        return next((s for s in self.sessions.values() if s.session_id == session_id), None)

    def link_frame(self, data: bytes) -> LinkFrame | None:
        """What the modem's rate control may know of a frame, sent or received; None
        for one of no open session of this station (decision 0116)."""
        try:
            header = decode_envelope(data, self.cfg.context).header
        except DecodeError:
            return None
        if not isinstance(header, SessionHeader):
            return None
        session = self.session_for(header.session_id)
        if session is None or session.state.phase is Phase.CLOSED:
            return None
        return LinkFrame(
            header.session_id,
            data=header.type in DATA_FRAMES,
            polls=header.poll,
            restart=session.key in self._robust_sessions,
        )

    # ======================================================== receiving

    def receive(
        self,
        data: bytes,
        snr_db: float | None = None,
        mode: int | None = None,
        at_ms: int | None = None,
    ) -> None:
        """A frame from the modem (spec 5.4), with what the modem measured on it, if
        anything, and when it finished arriving (``at_ms``, the adapter's clock,
        which the port maps to the station's; spec 3.6). The measurement is kept for
        the station the frame came from, dated by its arrival, so a frame an
        adapter delivers late never looks fresher than it is (decision 0078).
        Protocol timers still run from now: they govern what happens next."""
        self._rx_measure = (snr_db, mode, at_ms)
        try:
            self._receive(data)
        finally:
            self._rx_measure = None

    def link_report(self, callsign: str) -> tuple[int, float | None, int | None] | None:
        """(when, SNR in dB, mode) of the last frame from ``callsign`` the modem
        measured, or None if no frame from it carried a measurement."""
        return self._link_by_peer.get(callsign)

    def _receive(self, data: bytes) -> None:
        now = self.now()
        if self._floor_until > now:  # the answer came: the floor returns after the guard
            self._floor_until = min(self._floor_until, now + TURNAROUND_GUARD_MS)
        try:
            raw = decode_envelope(data, self.cfg.context)
        except DecodeError:
            return
        header = raw.header
        self._note_external(header, data, now)
        if isinstance(header, DiscoveryHeader):
            self._receive_discovery(header, raw.payload, now)
        else:
            self._receive_session(header, raw.payload, now)
        self._drain()

    def _receive_discovery(self, h: DiscoveryHeader, payload: memoryview, now: int) -> None:
        if h.destination not in (None, self.callsign) or h.source == self.callsign:
            return  # step 6: not for this station
        if self._discovery_replay.check(h.source, h.sequence, now) is not Verdict.ACCEPT:
            return  # step 7
        try:
            body = decode_body(h.type, payload)
        except DecodeError:
            return
        frame = Frame(h, body)
        self._heard(h.source, now, body.presence_ttl if isinstance(body, Beacon) else None)
        if isinstance(body, Beacon):
            said = (tlv.locator for tlv in body.tlvs if isinstance(tlv, MaidenheadLocator))
            self.presence.says(h.source, next(said, None))
            if self._beacon_machine is not None:
                self._post(("beacon",), StationsHeard(len(self.presence.recent(now))))
            return
        if isinstance(body, SessionRequest):
            self._route_request(frame, body)
        elif isinstance(body, SessionAccept | SessionReject):
            target = self._initiator_for(h.source, body.request_id)
            if target is not None:
                self._post(("session", target.key), FrameReceived(frame))
        elif isinstance(body, Resume):
            self._route_resume(frame, body, now)
        elif isinstance(body, ResumeAck):
            target = self.session_for(body.session_id)
            if target is not None and not target.responder:
                self._post(("session", target.key), FrameReceived(frame))

    def _route_request(self, frame: Frame, body: SessionRequest) -> None:
        source = frame.header.source  # type: ignore[union-attr]
        if not self._on_discovery() or self._moving():  # decision 0101 point 16
            where = "while a session moves" if self._moving() else "off the discovery frequency"
            self.log.append((self.now(), f"request from {source} {where}: ignored"))
            return
        existing = next(
            (
                s
                for s in self.sessions.values()
                if s.peer == source
                and s.state.request is not None
                and s.state.request.request_id == body.request_id
                and s.responder
            ),
            None,
        )
        if existing is not None:  # a duplicate request (spec 9.3)
            self._post(("session", existing.key), FrameReceived(frame))
            return
        calling = next(
            (
                s
                for s in self.sessions.values()
                if not s.responder and s.peer == source and s.state.phase is Phase.REQUEST_SENT
            ),
            None,
        )
        if calling is not None:  # glare (spec 6.7): the initiator machine decides
            self._post(("session", calling.key), FrameReceived(frame))
            return
        self._new_responder(frame, auto_accept=self.cfg.auto_accept)

    def _new_responder(self, frame: Frame, auto_accept: bool) -> None:
        session = self._new_session(Responder(self.cfg.station), responder=True)
        session.auto_accept = auto_accept
        self._post(("session", session.key), FrameReceived(frame))

    def _route_resume(self, frame: Frame, body: Resume, now: int) -> None:
        target = self.session_for(body.session_id)
        if target is not None and target.responder and target.state.phase is not Phase.CLOSED:
            self._post(("session", target.key), FrameReceived(frame))
            return
        # Only sessions still open stop the unknown-session answer: a closed one
        # lingering to answer duplicate DISCONNECTs is not held (spec 8.3, 8.5;
        # decision 0071), so its peer learns at once that it is gone.
        held = [
            s.session_id
            for s in self.sessions.values()
            if s.session_id is not None and s.state.phase is not Phase.CLOSED
        ]
        step = UnknownResume(self.callsign).handle(self._unknown, frame, now, held)
        self._unknown = step.state
        self._execute(("station",), step.actions)

    def _receive_session(self, h: SessionHeader, payload: memoryview, now: int) -> None:
        session = self.session_for(h.session_id)
        if session is None:
            self.log.append((now, f"discarded unknown session {h.session_id:08X}"))
            return  # step 6: unknown Session ID (A05)
        if h.dir_responder is session.responder:
            return  # step 6: our own direction
        taken = session.records_machine is not None and session.records_machine.config.packs
        if h.packed and not taken:
            return  # step 5: a flag that is reserved in this session (spec 5.6)
        verdict = session.window.check(h.sequence)
        if verdict is Verdict.STALE:
            return
        try:
            body = decode_body(h.type, payload)
        except DecodeError as error:
            if error.action is DecodeAction.ERROR and error.error_code is not None:
                self._post(("errors", session.key), Offence(h, error.error_code))
            return
        frame = Frame(h, body)
        closed = session.state.phase is Phase.CLOSED
        if verdict is Verdict.DUPLICATE:  # step 4: only the duplicate response (9.3)
            self._post(("session", session.key), DuplicateReceived(frame))
            data = isinstance(body, RecordSingle | RecordFragment | RecordCancel)
            if data and not closed:
                # Record data and cancels have their own answers (9.3; decision 0076).
                self._post(("receiver", session.key), DuplicateReceived(frame))
            return
        if closed:
            # A closed session lingers only to answer its DISCONNECT (spec 9.3):
            # nothing reaches its data machines, so it sends no data (invariant 7;
            # decision 0105).
            self._post(("session", session.key), FrameReceived(frame))
            return
        self._heard(session.peer, now)
        if h.type in ANSWERS and session.state.phase is Phase.CONNECTED:
            # An answer to something this station sent: the peer heard us, and we
            # hear it. That is two-way contact, renewed for as long as it lasts
            # (decision 0069); hearing any other frame is not.
            self._two_way(session.peer, now)
            # Answered in the robust mode after a recovery: the link is back, and
            # data returns to the link's own mode (decision 0071).
            self._robust_sessions.discard(session.key)
        self._route_frame(session, frame)

    def _route_frame(self, session: Session, frame: Frame) -> None:
        """A session frame, accepted, to every machine of the session."""
        # The record receiver goes first: spec 5.3 asks an answer to a POLL to
        # start with any due RECORD_ACK, so its ACK is queued before the session
        # machine's LINK_PROBE_REPLY (decision 0044).
        if session.receiver is not None:
            self._post(("receiver", session.key), FrameReceived(frame))
        self._post(("session", session.key), FrameReceived(frame))
        if session.channels is not None:
            self._post(("channels", session.key), FrameReceived(frame))
        if session.errors is not None:
            self._post(("errors", session.key), FrameReceived(frame))
        if session.records is not None:
            self._post(("records", session.key), FrameReceived(frame))
        if session.datagrams is not None:
            self._post(("datagrams", session.key), FrameReceived(frame))

    def _new_request_id(self, peer: str) -> int:
        """A random Request ID not reserved toward ``peer`` (spec 6.3, revision 12).
        The peer routes a request to any transaction it still holds with that ID,
        open or lingering after its close (6.7, 9.3), and would take a new request
        for it. So an ID stays reserved while its session lives, and for
        REQUEST_ID_REUSE_MS after it closes (decision 0075). A fresh draw only on a
        clash."""
        now = self.now()
        self._request_ids = {
            k: until for k, until in self._request_ids.items() if until is None or now < until
        }
        reserved = {rid for who, rid in self._request_ids if who == peer}
        request_id = self.rng.randint(1, 0xFFFF)
        while request_id in reserved:
            request_id = self.rng.randint(1, 0xFFFF)
        return request_id

    def _initiator_for(self, peer: str, request_id: int) -> Session | None:
        return next(
            (
                s
                for s in self.sessions.values()
                if not s.responder
                and s.peer == peer
                and s.state.request is not None
                and s.state.request.request_id == request_id
            ),
            None,
        )

    def _beacons(self, config: BeaconConfig) -> BeaconScheduler:
        """With the airtime of this station's BEACON on its link profile (spec 6.2,
        T_b), which the configured one only bounds from below (decision 0129)."""
        frame = BeaconScheduler(config).frame(BeaconState())
        airtime = self.port.on_air_ms(encode_frame(frame), True)
        return BeaconScheduler(replace(config, airtime_ms=max(config.airtime_ms, airtime)))

    # ========================================================= the queue

    def _post(self, target: Any, event: Event) -> None:
        if target[0] == "records" and isinstance(
            event, TimerFired | FrameSent | FrameNotSent | LinkResumed
        ):
            # Every event on which the sender acts on a timeout or starts a delivery
            # wait: it learns first whether the channel is shared now (decision 0107).
            self._events.append((target, ChannelShared(self._channel_shared())))
        self._events.append((target, event))

    def _channel_shared(self) -> bool:
        """Whether other stations' decoded frames took at least SHARED_FRACTION of
        the last SHARED_WINDOW_MS on the station's current frequency: a retune
        clears what was heard before it (decision 0107)."""
        start = self.now() - SHARED_WINDOW_MS
        while self._external and self._external[0][0] < start:
            self._external.popleft()
        busy = sum(airtime for _, airtime in self._external)
        return busy >= SHARED_FRACTION * SHARED_WINDOW_MS

    def _note_external(self, header: Any, data: bytes, now: int) -> None:
        """A decoded frame from a station this one has no session with counts
        towards the channel being shared (decision 0107). Its own peers' frames
        do not: they are told apart by session ID, or by callsign for discovery
        frames."""
        if isinstance(header, DiscoveryHeader):
            ours = header.source == self.callsign or any(
                s.peer == header.source for s in self.sessions.values()
            )
        else:
            ours = self.session_for(header.session_id) is not None or any(
                sid == header.session_id for _, _, sid in self.closed
            )
        if ours:
            return
        airtime = self.port.on_air_ms(data, True)
        if self._external and self._external[-1][0] == now:
            # Frames that arrive together shared a burst: its longest counts, once.
            airtime = max(airtime, self._external.pop()[1])
        self._external.append((now, airtime))

    def _drain(self) -> None:
        """Handles queued events one at a time, in arrival order."""
        if self._draining:
            return
        self._draining = True
        try:
            while self._events:
                target, event = self._events.popleft()
                self._handle(target, event)
        finally:
            self._draining = False
        self._pump()

    def _handle(self, target: Any, event: Event) -> None:
        now = self.now()
        kind = target[0]
        if kind == "beacon":
            assert self._beacon_machine is not None
            beacon_step = self._beacon_machine.step(self._beacon, event, now)
            self._beacon = beacon_step.state
            if any(isinstance(a, SendFrame) for a in beacon_step.actions):
                self._withdraw_beacon()  # one waits at most, the newest
            self._execute(target, beacon_step.actions)
            return
        if kind == "access":
            access_step = self._access.step(self._access_state, event, now)
            self._access_state = access_step.state
            self._execute(target, access_step.actions)
            return
        session = self.sessions.get(target[1])
        if session is None:
            return  # dropped since the event was queued
        if kind == "session":
            before = session.state.phase
            step = session.machine.step(session.state, event, now)
            session.state = step.state
            self._execute(target, step.actions)
            self._phase_changed(session, before)
        elif kind == "channels" and session.channels_machine is not None:
            assert session.channels is not None
            channel_step = session.channels_machine.step(session.channels, event, now)
            session.channels = channel_step.state
            self._execute(target, channel_step.actions)
        elif kind == "errors" and session.errors_machine is not None:
            assert session.errors is not None
            error_step = session.errors_machine.step(session.errors, event, now)
            session.errors = error_step.state
            self._execute(target, error_step.actions)
        elif kind == "records" and session.records_machine is not None:
            assert session.records is not None
            record_step = session.records_machine.step(session.records, event, now)
            had, session.records = session.records, record_step.state
            self._tell_progress(session, had)
            self._execute(target, record_step.actions)
        elif kind == "receiver" and session.receiver_machine is not None:
            assert session.receiver is not None
            receive_step = session.receiver_machine.step(session.receiver, event, now)
            session.receiver = receive_step.state
            self._execute(target, receive_step.actions)
        elif kind == "datagrams" and session.datagrams_machine is not None:
            assert session.datagrams is not None
            datagram_step = session.datagrams_machine.step(session.datagrams, event, now)
            session.datagrams = datagram_step.state
            self._execute(target, datagram_step.actions)
        elif kind == "ident":
            ident_step = self._ident.step(session.identity, event, now)
            session.identity = ident_step.state
            self._execute(target, ident_step.actions)
        elif kind == "qsy" and session.qsy_machine is not None:
            assert session.qsy is not None
            qsy_step = session.qsy_machine.step(session.qsy, event, now)
            session.qsy = qsy_step.state
            self._execute(target, qsy_step.actions)
        if kind == "records" and session.quiescing is not None:
            self._quiesce_check(session)

    # ==================================================== action executor

    def _execute(self, owner: Any, actions: tuple[Any, ...]) -> None:
        for action in actions:
            if isinstance(action, StartTimer):
                self._arm(owner, action.name, action.at_ms - self.now())
            elif isinstance(action, RequestRobustMode) and owner[0] == "session":
                self._robust_sessions.add(owner[1])
            elif isinstance(action, StartBackoff):
                self._arm(
                    owner, action.name, action.base_ms + self.rng.randint(0, action.jitter_ms)
                )
            elif isinstance(action, CancelTimer):
                self._timers.pop((owner, action.name), None)
            elif isinstance(action, SendFrame):
                self._enqueue(
                    owner,
                    action.frame,
                    isinstance(action, Resend),
                    action.robust,
                    action.not_after_ms,
                )
            elif isinstance(action, Notify):
                self._notify(owner, action)
            elif isinstance(action, ChannelClosed):
                # The channel's lifetime ended (spec 7.1, H02; decision 0074): its
                # records, acknowledgements and datagrams still waiting go first, then
                # its machines end, the sender told exactly which parts never left.
                withdrawn = self._withdraw_channel(owner[1], action.number)
                self._post(("records", owner[1]), ChannelGone(action.number, withdrawn))
                self._post(("receiver", owner[1]), ChannelGone(action.number))
                self._post(("datagrams", owner[1]), ChannelGone(action.number))
            elif isinstance(action, WithdrawControl):
                self._withdraw_control(owner[1], action.number, action.frame_type)
            elif isinstance(action, DatagramReceived):
                self._deliver_datagram(owner[1], action)
            elif isinstance(action, DatagramRefused):
                self._refused += 1
                self.record_results.append((self.now(), owner[1], action))
            elif isinstance(action, Acknowledge):
                # Piggybacking (spec 7.9, decision 0038): the newest RECORD_ACKs
                # replace the session's ones still waiting for the channel.
                self._drop_queued_acks(owner[1])
                for ack in action.frames:
                    self._enqueue(owner, ack)
            elif isinstance(action, WithdrawQueued):
                self._withdraw(owner[1], action.channel, action.record_id)
            elif isinstance(action, PollPeer):
                self._post(("session", owner[1]), ProbeNow())
            elif isinstance(action, RecordWithdrawn):
                self.withdrawn_records.append((self.now(), owner[1], action))
            elif isinstance(action, RecordComplete):
                self.received_records.append((self.now(), owner[1], action))
                self._deliver(owner[1], action)
            elif isinstance(action, RaiseError):
                self._post(("errors", owner[1]), Offence(action.header, action.code))
            elif isinstance(action, RecordDone | RecordRefused):
                self.record_results.append((self.now(), owner[1], action))
                if isinstance(action, RecordRefused):
                    self._refused += 1
                else:
                    result = RecordResult(
                        owner[1],
                        action.channel,
                        action.record_id,
                        action.outcome.value,
                        action.reason,
                    )
                    for listener in self._result_listeners:
                        listener(result)
            elif isinstance(action, BecomeResponder):
                self._new_responder(action.request, auto_accept=True)  # spec 6.7
            elif isinstance(action, StartQsy | ToQsy | Quiesce | QsyBegins | Retune | QsyFinished):
                self._qsy_action(owner[1], action)
            else:
                self.log.append((self.now(), f"{type(action).__name__}"))

    def _drop_queued_acks(self, key: int) -> None:
        self._tx.remove_where(
            lambda e: e.key == key and e.frame.header.type == FrameType.RECORD_ACK
        )

    def _withdraw(self, key: int, channel: int, record_id: int) -> None:
        """Drops a cancelled record's frames still waiting in the queue (0042)."""

        def ours(frame: Frame) -> bool:
            body = frame.body
            return (
                isinstance(body, RecordSingle | RecordFragment)
                and body.channel == channel
                and body.record_id == record_id
            )

        self._tx.remove_where(lambda e: e.key == key and ours(e.frame))

    def _withdraw_channel(self, key: int, number: int) -> frozenset[tuple[int, int]]:
        """Takes back from the queue every frame of channel ``number`` that has no
        meaning once it closed: record data, datagrams, and the channel's entries in
        RECORD_ACKs (an ACK left with no entry goes; one with entries for other
        channels keeps them). Frames of other channels stay. A frame already with the
        modem is not in the queue and finishes. Returns the record parts taken back,
        as (record ID, part index) (decision 0074)."""

        def without_channel(entry: Queued) -> Queued | None:
            body = entry.frame.body
            if entry.key != key:
                return entry
            if isinstance(body, RecordSingle | RecordFragment | Datagram):
                return None if body.channel == number else entry
            if isinstance(body, RecordAck) and any(e.channel == number for e in body.entries):
                others = tuple(e for e in body.entries if e.channel != number)
                if not others:
                    return None
                frame = Frame(entry.frame.header, replace(body, entries=others))
                return entry._replace(frame=frame, data=encode_frame(frame))
            return entry

        withdrawn = frozenset(
            (body.record_id, body.index if isinstance(body, RecordFragment) else 0)
            for entry in self._tx
            if entry.key == key
            and isinstance(body := entry.frame.body, RecordSingle | RecordFragment)
            and body.channel == number
        )
        self._tx.edit(without_channel)
        return withdrawn

    def _withdraw_control(self, key: int, number: int, frame_type: FrameType) -> None:
        """A channel transaction completed: copies of its OPEN or CLOSE still waiting
        are obsolete (decision 0074). Other channels' control frames stay."""

        def obsolete(entry: Queued) -> bool:
            body = entry.frame.body
            return (
                entry.key == key
                and entry.frame.header.type == frame_type
                and isinstance(body, ChannelOpen | ChannelClose)
                and body.channel == number
            )

        self._tx.remove_where(obsolete)

    def _arm(self, owner: Any, name: str, delay_ms: int) -> None:
        """A timer owned by ``owner``: a later start or a cancel by the same owner
        replaces it; no other owner can touch it."""
        key = (owner, name)
        armed = self._timers[key] = next(self._timer_numbers)

        def fire() -> None:
            if self._timers.get(key) == armed:
                del self._timers[key]
                self._post(owner, TimerFired(name, self.now()))
                self._drain()

        due = self.scheduler.now_ms + max(0, delay_ms)
        if owner[0] == "session" and name == "request":
            self._call_due[owner[1]] = due
        if owner[0] == "beacon":
            self._beacon_due = due
        self.scheduler.schedule(due, fire)

    def _notify(self, owner: Any, note: Notify) -> None:
        if owner == ("access",):
            if note.kind == "clear_to_send":
                self._transmit()
            elif note.kind == "channel_busy":
                self.notes.append((self.now(), None, note))
                self._channel_busy_failed()
            return
        key = owner[1] if len(owner) > 1 else None
        self.notes.append((self.now(), key, note))
        for listener in self._note_listeners:
            listener(key, note.kind)
        session = self.sessions.get(key) if key is not None else None
        if session is None:
            return
        self._channel_changed(session, note)
        if note.kind == "request" and session.responder:
            open_sessions = sum(
                1
                for s in self.sessions.values()
                if s is not session and s.state.phase not in (Phase.CLOSED, Phase.IDLE)
            )
            if open_sessions >= self.cfg.max_sessions:  # S08: busy, never silence
                self._post(("session", session.key), DeclineRequest(1))
            elif self.halves.blocked():  # spec 4.2: no history, no sessions
                retry = min(0xFFFF, self.halves.blocked_for_s())
                self._post(("session", session.key), DeclineRequest(1, retry))
            elif session.auto_accept:
                self.decide(session.key, accept=True)
        elif note.kind == "connected":
            self._session_up(session)
        elif note.kind == "channel_open" and note.reason is not None:
            self._post(("receiver", session.key), ChannelUp(note.reason))
            self._post(("datagrams", session.key), ChannelUp(note.reason))

    def _channel_changed(self, session: Session, note: Notify) -> None:
        kind, _, state = note.kind.partition("_")
        if kind != "channel" or note.reason is None or session.channels is None:
            return  # nothing about a channel, or one that this station could not even ask for
        channel = session.channels.get(note.reason)
        assert channel is not None
        status = note.retry_after_s if state == "refused" else None  # its second number
        change = ChannelChange(
            session.key, session.peer, channel.number, channel.app, state, status
        )
        for listener in self._channel_listeners:
            listener(change)

    # ================================================================ QSY

    def _qsy_action(self, key: int, action: Any) -> None:
        """The hand-offs between a session, its QSY machine, the transport and the
        station's frequency (decisions 0101, 0103)."""
        session = self.sessions.get(key)
        if session is None:
            return
        if isinstance(action, StartQsy):
            event: Event = MoveRequested(session.move_to, self._sole(session))
            self._post(("qsy", key), event)
        elif isinstance(action, ToQsy):
            if action.duplicate:
                self._post(("qsy", key), DuplicateReceived(action.frame))
            elif session.responder and isinstance(action.frame.body, QsyPropose):
                sole, goes = self._sole(session), self.moves_by_itself
                proposal = Proposed(action.frame, self._dial(), sole, goes)
                self._post(("qsy", key), proposal)
            else:
                self._post(("qsy", key), FrameReceived(action.frame))
        elif isinstance(action, Quiesce):
            session.quiescing = action.transition_id
            self._quiesce_check(session)
        elif isinstance(action, QsyBegins):
            session.quiescing = None
            self._post(("session", key), QsyStarted(action.transition_id))
        elif isinstance(action, Retune):
            self._retune(("qsy", key), action.transition_id, action.dial_hz)
        elif isinstance(action, QsyFinished):
            ended = QsyEnded(action.transition_id, action.outcome, action.moved)
            self._post(("session", key), ended)
            if action.frame is not None:  # the initiator's, which ended the transaction
                # The session's other machines had it when it was heard.
                self._post(("session", key), FrameReceived(action.frame))
            if action.outcome is QsyOutcome.STRANDED:
                self._strand()

    def _quiesce_check(self, session: Session) -> None:
        """Quiesced once no record of the session awaits an acknowledgement."""
        if session.quiescing is not None and (
            session.records is None or not session.records.records
        ):
            self._post(("qsy", session.key), Quiesced(session.quiescing))

    def _dial(self) -> int:
        assert self.dial_hz is not None  # a QSY machine exists only with QSY settings
        return self.dial_hz

    def _sole(self, session: Session) -> bool:
        """Whether ``session`` is the station's only one (decision 0101 point 16)."""
        return not any(
            s is not session and s.state.phase not in (Phase.CLOSED, Phase.IDLE)
            for s in self.sessions.values()
        )

    def _on_discovery(self) -> bool:
        return self.cfg.qsy is None or self.dial_hz == self.cfg.qsy.discovery_hz

    def _moving(self) -> bool:
        return any(s.state.phase is Phase.QSY for s in self.sessions.values())

    def _silent(self) -> bool:
        """Station-wide silence (decision 0101 point 17): a retune pending or
        settling, or a failed return to the discovery frequency."""
        return self.stranded or self._silent_for_move()

    def _silent_for_move(self) -> bool:
        return self._tuning is not None or self._tune_waiting is not None

    def _retune(self, owner: Any, transition_id: int, dial_hz: int) -> None:
        """One retune at a time, never during a burst: one asked for while a frame
        is on the air starts when the burst ends (decision 0103)."""
        if self._transmitting:
            self._tune_waiting = (owner, transition_id, dial_hz)
            return
        if owner is not None:
            # Copies of the transaction's frames still queued belong to the old
            # frequency: the machine has moved past them (decision 0103).
            key = owner[1]
            self._tx.remove_where(lambda e: e.key == key and _transaction_frame(e.frame))
        # What was heard belongs to the frequency the station leaves (decision 0107 point 2).
        self._external.clear()
        self._tuning = (owner, transition_id, dial_hz)
        self.log.append((self.now(), f"retuning to {dial_hz}"))
        self.port.retune(dial_hz)

    def _frequency_check(self) -> None:
        """Back to the discovery frequency once no session is left on a working one
        (decision 0101 point 19), after the closed session's last frames, its
        DISCONNECT_ACK and final CALLSIGN_ID, went out there (decision 0103)."""
        qsy = self.cfg.qsy
        if qsy is None or self.stranded or self._silent() or self._on_discovery():
            return
        if any(s.state.phase not in (Phase.CLOSED, Phase.IDLE) for s in self.sessions.values()):
            return
        if self._transmitting or any(entry.key is not None for entry in self._tx):
            return  # checked again when the burst ends
        self._retune(None, 0, qsy.discovery_hz)

    def _strand(self) -> None:
        self.stranded = True
        self.log.append((self.now(), "stranded: transmission stops until the operator retunes"))
        self.notes.append((self.now(), None, Notify("qsy_stranded")))

    # ========================================================= lifecycles

    def _new_session(self, machine: Initiator | Responder, responder: bool) -> Session:
        key, self._next_key = self._next_key, self._next_key + 1
        session = Session(
            key,
            machine,
            SessionState(),
            responder,
            ReplayWindow(self.cfg.anti_replay_window),
            0,  # spec 4.4: a session's sequence space starts at 0 (decision 0036)
        )
        self.sessions[key] = session
        return session

    def _fresh_half(self, peer: str, initiator: bool) -> int:
        """A random nonzero half, distinct from this station's open sessions in
        the same role, and not used with ``peer`` within the stale-frame horizon
        (spec 4.2). It is recorded, durably when there is a store, before use."""
        used = {
            (s.session_id >> 16 if initiator else s.session_id & 0xFFFF)
            for s in self.sessions.values()
            if s.session_id is not None and s.state.phase is not Phase.CLOSED
        }
        used |= self.halves.used(peer, initiator)
        if len(used) >= 0xFFFF:
            raise SessionsUnavailable(self.halves.horizon_ms // 1000)
        while True:
            half = self.rng.randint(1, 0xFFFF)
            if half not in used:
                try:
                    self.halves.record(peer, initiator, half)
                except StoreUnavailable:
                    raise SessionsUnavailable(0) from None
                return half

    def _own_params(self, app: ProfileRef) -> tuple[Tlv, ...]:
        support = next((a for a in self.apps if a.app == app), None)
        return () if support is None else support.params

    def _acceptance(self, session: Session) -> AcceptRequest:
        request = session.state.request
        assert request is not None
        results = tuple(answer_to(c.app, c.params, self.apps) for c in request.channels)
        return AcceptRequest(self._fresh_half(session.peer, initiator=False), results)

    def _session_up(self, session: Session) -> None:
        state = session.state
        assert (
            state.session_id is not None and state.request is not None and state.accept is not None
        )
        session.up = True
        session.channels_machine = Channels(
            ChannelConfig(session.responder, state.session_id, self.apps)
        )
        session.channels = ChannelsState()
        session.errors_machine = ErrorReporter(state.session_id, session.responder)
        session.errors = ErrorState()
        peer_cfg = state.accept if not session.responder else state.request
        sender = RecordSender(
            SenderConfig(
                state.session_id,
                session.responder,
                self.cfg.context.mtu,
                peer_cfg.max_record,
                peer_cfg.credit,
                frames_per_burst=self.cfg.frames_per_burst,
                ack_initial_ms=self.cfg.ack_initial_ms,
                fragment_max=self.cfg.fragment_max,
                packs=bool(state.accept.capabilities & Capability.PACKED_RECORDS),
            )
        )
        session.records_machine, session.records = sender, sender.initial()
        session.receiver_machine = RecordReceiver(
            ReceiverConfig(state.session_id, session.responder, self.cfg.station.max_record)
        )
        session.receiver = ReceiverState()
        negotiated = bool(state.accept.capabilities & Capability.DATAGRAM)
        session.datagrams_machine = Datagrams(
            DatagramConfig(state.session_id, session.responder, negotiated, self.cfg.context.mtu)
        )
        session.datagrams = DatagramState()
        if self.cfg.qsy is not None and state.accept.capabilities & Capability.QSY:
            machine = QsyResponder if session.responder else QsyInitiator
            session.qsy_machine = machine(self.cfg.qsy)
            session.qsy = QsyState(state.session_id)
        self._two_way(state.peer, self.now())  # the setup exchange completed
        setup = SetupChannels(state.request.channels, state.accept.channels)
        self._post(("channels", session.key), setup)
        if self.cfg.identification:
            self._post(("ident", session.key), SessionUp(state.session_id, session.responder))

    def _phase_changed(self, session: Session, before: Phase) -> None:
        phase = session.state.phase
        paused = (Phase.LINK_RECOVERY, Phase.QSY)
        if session.records is not None and phase is not before:
            # Spec 8.3: an outage spends no record retries (decision 0072); nor does
            # a move, whose frames wait the same way (decision 0103).
            if phase in paused and before not in paused:
                self._post(("records", session.key), LinkPaused())
            elif before in paused and phase is Phase.CONNECTED:
                self._post(("records", session.key), LinkResumed())
        if session.quiescing is not None and phase is not Phase.CONNECTED:
            # A local disconnect while quiescing ends the transaction (0101 point 18).
            session.quiescing = None
            self._post(("qsy", session.key), Abandon())
        if phase is not Phase.CLOSED or before is Phase.CLOSED:
            return
        if session.qsy_machine is not None:
            self._post(("qsy", session.key), Abandon())
        request = session.state.request
        if not session.responder and request is not None:
            # The peer may hold this transaction a while after the close: the ID stays
            # reserved for REQUEST_ID_REUSE_MS from now (decision 0075).
            key = (session.peer, request.request_id)
            self._request_ids[key] = self.now() + REQUEST_ID_REUSE_MS
        self.closed.append((self.now(), session.key, session.session_id))
        # Invariant 7: nothing of a closed session goes out except the answer to
        # its DISCONNECT and, below, the final CALLSIGN_ID (decision 0031). A refused
        # request was never a session: its answer goes out (decision 0126).
        answers = (FrameType.DISCONNECT_ACK, FrameType.SESSION_REJECT)
        self._tx.remove_where(lambda e: e.key == session.key and e.frame.header.type not in answers)
        # Shutdown: every machine of the session ends before its state goes, and
        # their last frames (CLOSE, the final CALLSIGN_ID) are queued now.
        if session.channels is not None:
            self._post(("channels", session.key), SessionEnding())
        if session.records is not None:
            self._post(("records", session.key), SessionEnding())
        if session.receiver is not None:
            self._post(("receiver", session.key), SessionEnding())
        if session.datagrams is not None:
            self._post(("datagrams", session.key), SessionEnding())
        if session.up and self.cfg.identification:
            self._post(("ident", session.key), SessionDown())
        self.scheduler.schedule(
            self.scheduler.now_ms + CLOSED_LINGER_MS, lambda: self._drop(session.key)
        )
        self.scheduler.schedule(self.scheduler.now_ms, self._frequency_check)

    def _drop(self, key: int) -> None:
        session = self.sessions.pop(key, None)
        self._call_due.pop(key, None)
        if session is not None:
            for timer in [k for k in self._timers if len(k[0]) > 1 and k[0][1] == key]:
                del self._timers[timer]

    # =========================================================== sending

    def _enqueue(
        self,
        owner: Any,
        frame: Frame,
        resend: bool = False,
        robust: bool = True,
        not_after_ms: int | None = None,
    ) -> None:
        session_key = owner[1] if len(owner) > 1 else None
        sender = None if session_key is None else self.sessions.get(session_key)
        answer = frame.header.type is FrameType.DISCONNECT_ACK  # to a peer heard closing (8.5)
        if sender is not None and sender.left and not answer:
            return
        frame = self._with_credit(frame)
        if self._still_queued(frame, session_key):
            # A repeat of a frame still waiting for the channel adds nothing:
            # one copy waits, however long the channel or duty cycle holds it.
            self.log.append((self.now(), f"repeat of queued {FrameType(frame.header.type).name}"))
            return
        header = frame.header
        if isinstance(header, DiscoveryHeader):
            header = replace(header, sequence=self._discovery_sequence.take())
        else:
            session = self._session_by_id(header.session_id)
            if session is None:
                return
            header = replace(header, sequence=session.next_sequence)
            session.next_sequence = (session.next_sequence + 1) % SEQUENCE_SPACE
        stamped = Frame(header, frame.body)
        lane, flow = self._lane(stamped, session_key)
        data = encode_frame(stamped)
        longest = self.cfg.context.discovery_max
        if isinstance(header, DiscoveryHeader) and len(data) > longest:
            # No modem of this link profile sends it: nothing is keyed for it.
            what = FrameType(header.type).name
            self.log.append((self.now(), f"{what} of {len(data)} bytes, at most {longest}"))
            if session_key is not None:
                self._post(("session", session_key), FrameTooLong(stamped))
            return
        self._tx.push(Queued(stamped, data, session_key, lane, flow, robust, not_after_ms, resend))
        if self._data_of(stamped, session_key) in self._held:
            self._cancel_held()

    def _lane(self, frame: Frame, key: int | None) -> tuple[Lane, Flow]:
        """Spec 7.9: control first, then data in the class of its channel's
        application, retransmissions included (decisions 0044, 0077)."""
        body = frame.body
        if not isinstance(body, RecordSingle | RecordFragment | Datagram):
            return Lane.CONTROL, (key, -1)
        session = self.sessions.get(key) if key is not None else None
        channel = (
            None
            if session is None or session.channels is None
            else session.channels.get(body.channel)
        )
        klass = (
            Priority.NORMAL
            if channel is None
            else self.cfg.priorities.get(channel.app, Priority.NORMAL)
        )
        return Lane(Lane.INTERACTIVE + klass - Priority.INTERACTIVE), (key, body.channel)

    def set_link_quality(self, quality: Quality) -> None:
        """Spec 7.9, 11.6: as link quality degrades, bulk pauses first, then normal,
        then all but small records, and on Lost all data waits while every connected
        session enters recovery (8.3), as a lost link would make it (decision
        0077). Control traffic always stays eligible."""
        lost = quality is Quality.LOST and self._tx.quality is not Quality.LOST
        self._tx.quality = quality
        if lost:
            for session in list(self.sessions.values()):
                if session.state.phase is Phase.CONNECTED:
                    self._post(("session", session.key), LinkLost())
            self._drain()
        self._pump()

    def _with_credit(self, frame: Frame) -> Frame:
        """A LINK_PROBE_REPLY carries the receiver's current credit: the session
        machine that builds it knows none (spec 7.7, decision 0040)."""
        body, header = frame.body, frame.header
        if not isinstance(body, LinkProbeReply) or not isinstance(header, SessionHeader):
            return frame
        session = self._session_by_id(header.session_id)
        if session is None or session.receiver is None or session.receiver_machine is None:
            return frame
        return Frame(
            header, replace(body, credit=session.receiver_machine.credit(session.receiver))
        )

    def _still_queued(self, frame: Frame, session_key: int | None) -> bool:
        """An identical frame (same kind, envelope and body; only the sequence
        number would differ) is still waiting in the queue (decision 0032)."""
        unstamped = replace(frame.header, sequence=0)
        return any(
            key == session_key
            and queued.body == frame.body
            and replace(queued.header, sequence=0) == unstamped
            for queued, _, key, *_ in self._tx
        )

    def _session_by_id(self, session_id: int) -> Session | None:
        return next((s for s in self.sessions.values() if s.session_id == session_id), None)

    def call_first(self, key: int | None) -> None:
        """The operator sends the call of session ``key`` himself: it goes before whatever
        else waits, and channel access starts over for it, so that its time does not run
        out just then. None: no longer (decision 0160)."""
        self._first = key
        if key is not None and not self._transmitting:
            self._post(("access",), Sent())
            self._drain()

    def _next_allowed(self) -> int | None:
        now = self.now()
        if self._first is not None:
            for index, entry in enumerate(self._tx):
                if entry.key == self._first and self._sendable(entry, now):
                    return index
        return self._tx.choose(lambda entry: self._sendable(entry, now))

    def _sendable(self, entry: Queued, now: int) -> bool:
        """Whether a queued frame may go out now: not held by the start-up silence;
        not past its deadline, so a record never reaches the radio after its expiry
        however long it waited (its expiry timer then withdraws it; decision 0072);
        and not a frame of a session that is recovering (spec 8.3; decision 0071),
        whose own frames wait, kept, while only RESUME and RESUME_ACK go out. A
        frame already with the modem finishes; nothing more is picked."""
        frame = entry.frame
        if self._silence is not None and not self._silence.allows(frame, now):
            return False
        if entry.not_after_ms is not None and now >= entry.not_after_ms:
            return False
        if self._held and self._data_of(frame, entry.key) in self._held:
            return False
        if self._silent():
            return False
        if isinstance(frame.header, DiscoveryHeader):
            if frame.header.type in RECOVERY_FRAMES:
                # RESUME and RESUME_ACK belong to a session and go where it is: a
                # moved session recovers on its working frequency (0101 point 19;
                # decision 0104 corrects 0103 point 4).
                return True
            # The rest announce a station or open a session: only on the discovery
            # frequency, and none while a session moves (0101 point 16).
            return self._on_discovery() and not self._moving()
        session = self._session_by_id(frame.header.session_id)
        if session is None:
            return True
        if session.state.phase is Phase.QSY:
            return _transaction_frame(frame) or frame.header.type == FrameType.DISCONNECT_ACK
        return session.state.phase not in HELD_PHASES

    def _floor_held(self) -> bool:
        """True while the peer has the floor; a retry is scheduled for its end."""
        wait = self._floor_until - self.now()
        if wait <= 0:
            return False
        self._retry_at(self.scheduler.now_ms + wait)
        return True

    def _pump(self) -> None:
        """Starts channel access for the next allowed frame, one burst at a time;
        the frame goes to the radio once access reports the channel clear."""
        if self._transmitting or self._retry_scheduled or not self._tx:
            return
        if self._floor_held():
            return
        if self._next_allowed() is None:
            # Held: by the start-up silence (retry when it ends), or by a session's
            # recovery (its next phase change pumps again).
            if self._silence is not None and self._silence.until_ms > self.now():
                self._retry_at(self.scheduler.now_ms + (self._silence.until_ms - self.now()))
            return
        phase = self._access_state.phase
        if phase is Access.CLEAR:
            self._transmit()
        elif phase in (Access.IDLE, Access.FAILED):
            self._post(("access",), WantToSend())
            self._drain()

    def _transmit(self) -> None:
        if self._transmitting or self._next_allowed() is None:
            return
        self._post(("access",), Sent())  # this attempt ends channel access
        restore = self._tx.saved()
        frames, data, robust = self._compose()
        refused = self.port.transmit(data, robust=robust)
        if refused is not None:
            restore()
            reason, at = refused
            self.log.append((self.now(), f"radio refused: {reason}"))
            self._retry_at(at if at is not None else self.scheduler.now_ms + RETRY_BUSY_MS)
            self._drain()
            return
        self._transmitting = True
        self._in_flight = frames
        self._shares = self._shared_by(frames, data)
        self._drain()

    def _compose(self) -> tuple[tuple[Frame, ...], tuple[bytes, ...], bool]:
        """Takes the next burst from the queue: the scheduler's next frame, then the
        ones after it while they fit and may travel together (decision 0115). A
        burst ends with a frame that carries POLL, since the peer answers what it
        holds when it reads the POLL."""
        frames: list[Frame] = []
        data: list[bytes] = []
        taken: list[Queued] = []
        robust = True
        while (index := self._next_allowed()) is not None:
            entry = self._tx[index]
            # A session told to fall back to the robust mode (spec 8.3 step 2) sends
            # everything robust until the peer answers it again (decision 0071).
            needs_robust = entry.robust or entry.key in self._robust_sessions
            if not frames:
                robust = needs_robust
                frame, raw = self._commit_stamped(entry.frame, entry.data, entry.key, robust)
            else:
                frame, raw = entry.frame, entry.data
                if needs_robust and not robust:
                    break
                if not _shares_a_burst(frame) or not self.port.fits((*data, raw), robust):
                    break
            taken.append(self._tx.take(index))
            frames.append(frame)
            data.append(raw)
            if not _shares_a_burst(frame) or _polls(frame):
                break
        self._tx.hand_over(taken)
        return tuple(frames), tuple(data), robust

    def _commit_stamped(
        self, frame: Frame, data: bytes, key: int | None, robust: bool
    ) -> tuple[Frame, bytes]:
        """A repeated COMMIT names the instant fixed by the first one on the air,
        counted from its own TX completion (spec 12.3; decision 0103)."""
        body = frame.body
        session = self.sessions.get(key) if key is not None else None
        if not isinstance(body, QsyCommit) or session is None or session.qsy is None:
            return frame, data
        instant = session.qsy.instant_ms
        if instant is None or session.qsy.transition_id != body.transition_id:
            return frame, data
        completion = self.now() + self.port.on_air_ms(data, robust)
        remaining = max(0, instant - completion) // 100
        stamped = Frame(frame.header, replace(body, remaining_delay_100ms=remaining))
        return stamped, encode_frame(stamped)

    def _channel_busy_failed(self) -> None:
        """Spec 6.2: the channel stayed busy for the maximum deferral. The try
        fails visibly; the frame is dropped, and its machine's own retry, if
        any, sends it again later."""
        index = self._next_allowed()
        if index is not None:
            frame, _, key, *_ = self._tx.take(index)
            self._not_sent(frame, key)
            self.log.append(
                (self.now(), f"channel busy: {FrameType(frame.header.type).name} not sent")
            )

    def channel_busy(self, busy: bool, at_ms: int) -> None:
        """The port: the adapter's busy detector assessed the channel at ``at_ms``
        (spec 3.5 item 6, 3.6; decision 0078)."""
        self._post(("access",), ChannelBusy(at_ms) if busy else ChannelQuiet(at_ms))
        self._drain()

    def channel_unknown(self) -> None:
        """The port: the adapter was lost, so no assessment holds (decision 0078)."""
        self._post(("access",), ChannelUnknown())
        self._drain()

    def _retry_at(self, at_ms: int) -> None:
        self._retry_scheduled = True

        def retry() -> None:
            self._retry_scheduled = False
            self._pump()

        self.scheduler.schedule(max(at_ms, self.scheduler.now_ms), retry)

    def _sent(self, frame: Frame) -> None:
        """A frame is on the air: the machines that track it learn so."""
        header = frame.header
        if _polls(frame) or header.type is FrameType.CHANNEL_OPEN:  # the peer answers now
            self._floor_until = self.now() + self.cfg.poll_floor_ms
        carries_callsign = isinstance(header, DiscoveryHeader) or header.type in (
            FrameType.DISCONNECT,
            FrameType.CALLSIGN_ID,
        )
        if isinstance(frame.body, Beacon):
            self._post(("beacon",), FrameSent(frame))
            for heed in self._beacon_listeners:
                heed()
        for session in list(self.sessions.values()):
            if isinstance(header, SessionHeader) and header.session_id == session.session_id:
                self._post(("session", session.key), FrameSent(frame))
                if session.qsy_machine is not None:
                    self._post(("qsy", session.key), FrameSent(frame))
                if session.records is not None:
                    self._post(("records", session.key), FrameSent(frame))
                if session.receiver is not None:
                    self._post(("receiver", session.key), FrameSent(frame))
            if carries_callsign and session.identity.session_id is not None:
                self._post(("ident", session.key), CallsignSent())
        self._drain()

    def transmitted(self, ok: bool, air_ms: int = 0) -> None:
        """The port: the burst ended, after ``air_ms`` on the air. ``ok`` means the adapter
        reported the job completed, its frames were transmitted locally; it says nothing about
        reception, which only the peer's answers confirm. A burst that failed,
        was cancelled or was cut short counts as not sent: no machine learns of
        it, so keepalive and identification are never fooled (decision 0030)."""
        frames, self._in_flight = self._in_flight, ()
        self._tx.hand_over([])
        # Still transmitting as far as the rest is concerned until every frame has
        # been told of: the last one may have given the peer the floor.
        if not ok:
            self.log.append((self.now(), "burst failed"))
        for frame in frames:
            if ok:
                self._sent(frame)
            elif isinstance(frame.header, SessionHeader):
                session = self._session_by_id(frame.header.session_id)
                self._not_sent(frame, None if session is None else session.key)
                self._drain()
            elif isinstance(frame.body, Beacon):
                self._not_sent(frame, None)
                self._drain()
        # Before the next burst, and after the machines know what was on the air.
        for (key, app), share in self._shares.items():
            for listener in self._air_listeners:
                listener(key, app, round(share * air_ms))
        self._burst_over()

    def not_keyed(self, reason: str, retry_at: int | None = None) -> None:
        """The port: the burst it took was not keyed after all, for ``reason``, such as
        a channel that became busy while the radio was checked. It is the refusal of
        ``RadioPort.transmit`` come late (decision 0122): nothing was on the air, no
        machine is told and no failure counts. The frames wait first in line again, as
        they were numbered, except those withdrawn meanwhile, and channel access starts
        again at ``retry_at``, or after a short wait."""
        assert self._transmitting
        self.log.append((self.now(), f"radio did not key: {reason}"))
        self._in_flight = ()
        self._tx.put_back()
        self._forget_repeats()
        self._retry_at(retry_at if retry_at is not None else self.scheduler.now_ms + RETRY_BUSY_MS)
        self._burst_over()

    def _burst_over(self) -> None:
        """The radio is free again: a retune that waited for it goes first."""
        self._transmitting = False
        waiting, self._tune_waiting = self._tune_waiting, None
        if waiting is not None:
            self._retune(*waiting)
        self._pump()
        self._frequency_check()

    def _forget_repeats(self) -> None:
        """One copy of a frame waits (decision 0032): a repeat queued while the first
        was with the radio goes now that the first is back."""
        seen: list[tuple[int | None, Frame]] = []

        def first(entry: Queued) -> Queued | None:
            frame = entry.frame
            same = (entry.key, Frame(replace(frame.header, sequence=0), frame.body))
            if same in seen:
                return None
            seen.append(same)
            return entry

        self._tx.edit(first)

    def _not_sent(self, frame: Frame, key: int | None) -> None:
        """A frame did not go on the air: its machine learns so, and a record machine
        queues it again (K02)."""
        if isinstance(frame.body, Beacon):
            self._post(("beacon",), FrameNotSent(frame))
        session = self.sessions.get(key) if key is not None else None
        if session is not None:
            self._post(("session", session.key), FrameNotSent(frame))
        if session is not None and session.records is not None:
            self._post(("records", session.key), FrameNotSent(frame))
        if session is not None and session.qsy_machine is not None:
            self._post(("qsy", session.key), FrameNotSent(frame))

    def register_application(self, app: ProfileRef, handler: RecordHandler) -> None:
        """Every complete record on a channel of ``app`` goes to ``handler`` (spec 7.5)."""
        self._applications[app] = handler

    def serve(self, support: AppSupport, handler: RecordHandler) -> None:
        """From now on this station serves the application ``support``, in the sessions that
        are open too: it accepts the channels that a peer opens for it, and may open some
        itself (decision 0168)."""
        others = tuple(a for a in self.apps if a.app != support.app)
        self._serve_only((*others, support))
        self.register_application(support.app, handler)

    def withdraw(self, app: ProfileRef) -> None:
        """This station no longer serves ``app``: a new channel for it is refused, and its
        channels close. Their records end as with every channel that closes (spec 7.1)."""
        self._serve_only(tuple(a for a in self.apps if a.app != app))
        for session in self.sessions.values():
            for channel in () if session.channels is None else session.channels.of(app):
                self._post(("channels", session.key), CloseChannel(channel.number))
        self._drain()
        self._applications.pop(app, None)

    def _serve_only(self, apps: tuple[AppSupport, ...]) -> None:
        self.apps = apps
        for session in self.sessions.values():
            if session.channels_machine is not None:
                config = replace(session.channels_machine.config, apps=apps)
                session.channels_machine = Channels(config)

    def open_channel(self, key: int, app: ProfileRef) -> int | None:
        """A channel of ``app`` in the session ``key``: the one that is there, open or being
        opened, or else a new one that the peer is asked for. Returns its number, or None if
        none can be asked for: ``app`` is not served here, the session is not connected or is
        about to move, or it has no channel free. ``on_channel`` tells the peer's answer.

        Not from inside the runtime's own event handling, as for send_record."""
        if self._draining:
            raise RuntimeError("open_channel called from inside an event handler; schedule it")
        session = self.sessions.get(key)
        if session is None or session.channels is None or session.quiescing is not None:
            return None
        if session.state.phase is not Phase.CONNECTED:
            return None
        if not session.channels.of(app):
            self._post(("channels", key), OpenChannel(app))
            self._drain()
        return next((c.number for c in session.channels.of(app)), None)

    def close_channel(self, key: int, channel: int) -> None:
        """Closes a channel of the session ``key``; its records end as spec 7.1 says."""
        self._post(("channels", key), CloseChannel(channel))
        self._drain()

    def on_channel(self, listener: Callable[[ChannelChange], None]) -> None:
        """``listener`` hears of every channel that opens, is refused or closes."""
        self._channel_listeners.append(listener)

    def _deliver(self, key: int, record: RecordComplete) -> None:
        session = self.sessions.get(key)
        if session is None or session.channels is None:
            return
        channel = session.channels.get(record.channel)
        handler = None if channel is None else self._applications.get(channel.app)
        if channel is None or handler is None:
            return  # no application yet: it may answer later, or the timeout rejects it
        received = ReceivedRecord(
            key, session.peer, record.channel, channel.app, record.record_id, record.data
        )
        answer = handler(received)
        if answer is not None:
            self._post(
                ("receiver", key),
                AppAnswer(record.channel, record.record_id, answer.accepted, answer.reason),
            )

    def answer_record(
        self, key: int, channel: int, record_id: int, accepted: bool, reason: int | None = None
    ) -> None:
        """The application's answer to a record it received (spec 7.5)."""
        self._post(("receiver", key), AppAnswer(channel, record_id, accepted, reason))
        self._drain()

    def _heard(self, callsign: str, now: int, beacon_ttl_s: int | None = None) -> None:
        measure = self._rx_measure
        arrived = now if measure is None or measure[2] is None else min(measure[2], now)
        if measure is not None and measure[0] is not None:
            self._link_by_peer[callsign] = (arrived, measure[0], measure[1])
        before = self.presence.presence(callsign, now)
        self.presence.heard(callsign, arrived, beacon_ttl_s)
        for gone in self.presence.expire(now):
            self._link_by_peer.pop(gone, None)
        self._station_changed(callsign, before)

    def _two_way(self, callsign: str, now: int) -> None:
        before = self.presence.presence(callsign, now)
        was_reachable = self.presence.reachable(callsign, now)
        self.presence.exchanged(callsign, now)
        self._station_changed(callsign, before, was_reachable)

    def _station_changed(
        self, callsign: str, before: object, was_reachable: bool | None = None
    ) -> None:
        now = self.now()
        after = self.presence.presence(callsign, now)
        reachable = self.presence.reachable(callsign, now)
        if after != before or (was_reachable is not None and reachable != was_reachable):
            for listener in self._station_listeners:
                listener(callsign, after.value, reachable)

    def on_station(self, listener: Callable[[str, str, bool], None]) -> None:
        """``listener`` hears (callsign, presence, reachable) when a station is first
        heard, or its presence or reachability changes (spec 6.2)."""
        self._station_listeners.append(listener)

    def on_beacon(self, listener: Callable[[], None]) -> None:
        """``listener()`` for each beacon of this station that was on the air."""
        self._beacon_listeners.append(listener)

    def on_record_result(self, listener: Callable[[RecordResult], None]) -> None:
        """``listener`` hears the final outcome of every record this station sent."""
        self._result_listeners.append(listener)

    def on_session_event(self, listener: Callable[[int | None, str], None]) -> None:
        """``listener`` hears each session event by kind ("connected",
        "channel_open", "closed" and the others of the session machines)."""
        self._note_listeners.append(listener)

    def channels_to(self, peer: str, app: ProfileRef) -> list[ChannelLink]:
        """The open channels of ``app`` in connected sessions with ``peer``."""
        links = []
        for session in self.sessions.values():
            if session.peer != peer or session.state.phase is not Phase.CONNECTED:
                continue
            if session.quiescing is not None:  # moving soon: no new records (0101 point 1)
                continue
            if session.channels is None:
                continue
            for number in session.channels.open_numbers():
                channel = session.channels.get(number)
                if channel is not None and channel.app == app:
                    params = tuple((t.type, t.value) for t in channel.peer_params)
                    links.append(ChannelLink(session.key, peer, number, app, params))
        return links

    def register_datagram_handler(
        self, app: ProfileRef, handler: Callable[[ReceivedDatagram], None]
    ) -> None:
        """Every datagram on a channel of ``app`` goes to ``handler`` (spec 7.8)."""
        self._datagram_handlers[app] = handler

    def send_datagram(self, key: int, channel: int, payload: bytes) -> bool:
        """Sends ``payload`` once, unacknowledged (spec 7.8); False if nothing was
        sent: no DATAGRAM capability, channel not open, or too large (D01)."""
        if self._draining:  # as for send_record (decision 0063)
            raise RuntimeError("send_datagram called from inside an event handler; schedule it")
        session = self.sessions.get(key)
        if session is None or session.datagrams is None:
            return False
        before = self._refused
        self._post(("datagrams", key), SendDatagram(channel, payload))
        self._drain()
        return self._refused == before

    def _deliver_datagram(self, key: int, datagram: DatagramReceived) -> None:
        self.received_datagrams.append((self.now(), key, datagram))
        session = self.sessions.get(key)
        channel = (
            None
            if session is None or session.channels is None
            else session.channels.get(datagram.channel)
        )
        handler = None if channel is None else self._datagram_handlers.get(channel.app)
        if session is not None and channel is not None and handler is not None:
            handler(
                ReceivedDatagram(key, session.peer, datagram.channel, channel.app, datagram.payload)
            )

    def _data_of(self, frame: Frame, key: int | None) -> ProfileRef | None:
        """The application whose data ``frame`` carries, or None."""
        body = frame.body
        if not isinstance(body, RecordSingle | RecordFragment | Datagram):
            return None
        return self._application(key, body.channel)

    def _application(self, key: int | None, number: int) -> ProfileRef | None:
        session = self.sessions.get(key) if key is not None else None
        channels = None if session is None else session.channels
        channel = None if channels is None else channels.get(number)
        return None if channel is None else channel.app

    def _shared_by(
        self, frames: tuple[Frame, ...], data: tuple[bytes, ...]
    ) -> dict[tuple[int | None, ProfileRef], float]:
        """What part of a burst each application has in each session, by its bytes: its data,
        and what withdraws it."""
        shares: dict[tuple[int | None, ProfileRef], float] = {}
        whole = sum(map(len, data))
        for frame, raw in zip(frames, data, strict=True):
            if not isinstance(frame.header, SessionHeader):
                continue
            session = self._session_by_id(frame.header.session_id)
            key = None if session is None else session.key
            app = self._data_of(frame, key)
            if isinstance(frame.body, RecordCancel):
                app = self._application(key, frame.body.channel)
            if app is not None:
                shares[key, app] = shares.get((key, app), 0.0) + len(raw) / whole
        return shares

    def on_air(self, listener: Callable[[int | None, ProfileRef, int], None]) -> None:
        """``listener`` hears in which session an application had the radio, and for how many
        milliseconds of each burst, repeats included, also when the burst failed."""
        self._air_listeners.append(listener)

    def on_progress(self, listener: Callable[[RecordProgress], None]) -> None:
        """``listener`` hears of each record in several parts, whenever the peer has more of them.
        The outcome of the record is told in ``on_record_result``."""
        self._progress_listeners.append(listener)

    def _tell_progress(self, session: Session, before: SenderState) -> None:
        if not self._progress_listeners or session.records is None:
            return
        for (channel, record_id), record in session.records.records.items():
            was = before.records.get((channel, record_id))
            if was is None or len(was.held) == len(record.held):
                continue
            progress = RecordProgress(
                session.key, channel, record_id, len(record.held), len(record.parts)
            )
            for listener in self._progress_listeners:
                listener(progress)

    def hold(self, app: ProfileRef, held: bool) -> None:
        """Holds the data of ``app`` back, or lets it go again. What of it waits to be sent,
        now or later while it is held, repeats included, is withdrawn as if the application
        had cancelled its record (spec 7.6)."""
        if not held:
            self._held.discard(app)
            self._pump()
            return
        self._held.add(app)
        self._cancel_held()
        self._drain()

    def _cancel_held(self) -> None:
        records = {
            (entry.key, entry.frame.body.channel, entry.frame.body.record_id)
            for entry in self._tx
            if isinstance(entry.frame.body, RecordSingle | RecordFragment)
            and self._data_of(entry.frame, entry.key) in self._held
        }
        for key, channel, record_id in sorted(records, key=str):
            self._post(("records", key), CancelRecord(channel, record_id))

    def record_ms(self, key: int, channel: int, size: int) -> int:
        """How long a record of ``size`` bytes would be on the air now, without repeats: the
        frames it is sent in, as many to a burst as the modem says fit."""
        sender = self.sessions[key].records_machine
        assert sender is not None
        parts, cfg = sender.split(bytes(size)), sender.config
        header = SessionHeader(FrameType.RECORD_SINGLE, cfg.session_id, 0, cfg.responder, False)
        bodies: list[Body] = [RecordSingle(channel, 0, parts[0])]
        if len(parts) > 1:
            header = replace(header, type=FrameType.RECORD_FRAGMENT)
            bodies = [RecordFragment(channel, 0, i, len(parts), p) for i, p in enumerate(parts)]
        frames = [encode_frame(Frame(header, body)) for body in bodies]
        total, burst = 0, tuple[bytes, ...]()
        for frame in frames:
            if burst and not self.port.fits((*burst, frame), False):
                total += self.port.burst_ms(burst, False)
                burst = ()
            burst = (*burst, frame)
        return total + self.port.burst_ms(burst, False)

    def cancel_record(self, key: int, channel: int, record_id: int) -> None:
        """The application withdraws a record it sent (spec 7.6); the outcome
        follows in ``record_results``."""
        self._post(("records", key), CancelRecord(channel, record_id))
        self._drain()

    def send_record(
        self, key: int, channel: int, data: bytes, expires_in_ms: int | None = None
    ) -> int | None:
        """Sends ``data`` as a record on an open channel of the session ``key``;
        returns its record ID, or None if it could not start (size, too many
        outstanding, channel not open). The outcome follows in
        ``record_results`` (decision 0033).

        Not from inside the runtime's own event handling (a listener or record
        handler): there the record could only be queued, and its ID and refusal
        would not be known yet. Such a caller schedules the send instead
        (decision 0063)."""
        if self._draining:
            raise RuntimeError("send_record called from inside an event handler; schedule it")
        session = self.sessions.get(key)
        if session is None or session.records is None or session.channels is None:
            return None
        if channel not in session.channels.open_numbers():
            return None
        if session.quiescing is not None or session.state.phase is Phase.QSY:
            return None  # moving: no new records start (decision 0101 point 1)
        record_id = session.records.next_id.get(channel, 0)
        before = self._refused
        expiry = None if expires_in_ms is None else self.now() + expires_in_ms
        self._post(("records", key), SendRecord(channel, data, expiry))
        self._drain()
        return record_id if self._refused == before else None


def _shares_a_burst(frame: Frame) -> bool:
    """Whether ``frame`` may travel in a burst with others. Frames that open, close,
    recover or move a session change what may follow them, so they go alone."""
    return frame.header.type in SHARED_BURST_FRAMES and not _transaction_frame(frame)


def _polls(frame: Frame) -> bool:
    return isinstance(frame.header, SessionHeader) and frame.header.poll


def _transaction_frame(frame: Frame) -> bool:
    """A frame of a QSY transaction: a QSY frame, or a LINK_PROBE or reply that
    carries a transition ID (decision 0101 point 10)."""
    if frame.header.type in QSY_FRAMES:
        return True
    body = frame.body
    return isinstance(body, LinkProbe | LinkProbeReply) and body.transition_id != 0
