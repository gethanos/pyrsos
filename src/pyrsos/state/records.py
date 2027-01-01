# SPDX-License-Identifier: AGPL-3.0-or-later
"""Record sender of one session (spec 7.2, 7.4, 7.6, A.4; T4.1).

The sender splits each record into RECORD_SINGLE or fragments that fill the
MTU, numbers records per channel from 0, and sends new fragments only within
the peer's credit. When the polled last frame of a round is on the air
(``FrameSent``), it waits for a RECORD_ACK up to the ACK timeout measured
from the round trips (spec A.4, decision 0033); on timeout it resends only
the fragments not yet held, each as a new frame, with POLL on the last one.
Held indexes accumulate and never clear; RECEIVED stops retransmission;
ACCEPTED and REJECTED end the record. Retries are bounded per fragment.

The sender paces new data when its own feedback and the station's view of the
channel both point to contention (decision 0107). Its loss estimate rises when
a delivery ACK timer it acts on expires and falls on the first ACK entry that
answers a record's round. With sustained loss while the channel is shared
(other stations' decoded traffic, as the runtime reports it), a timeout opens
or halves a congestion window on new parts, once per episode; answered rounds
grow it by about one part per window, and it is lifted at the peer's initial
credit. On a shared channel each new delivery ACK wait is also stretched at
random by up to STRETCH x L of itself. Retransmissions are never held back by
the window; off a shared channel nothing changes.

A frame whose burst did not go on the air (``FrameNotSent``) is queued again
as a new attempt. A closed channel ends its records REJECTED 0x03, and the
session ending ends the rest as "delivery unknown" or "not sent".
"""

from __future__ import annotations

import enum
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType

from pyrsos.codec import Frame, SessionHeader
from pyrsos.codec.constants import SESSION_OVERHEAD
from pyrsos.codec.frames import (
    AckAccepted,
    AckPartial,
    AckReceived,
    AckRejected,
    Body,
    LinkProbeReply,
    RecordAck,
    RecordCancel,
    RecordFragment,
    RecordSingle,
)
from pyrsos.codec.packing import packed
from pyrsos.codec.registry import FrameType
from pyrsos.state.channels import SessionEnding
from pyrsos.state.interface import (
    Action,
    CancelTimer,
    Event,
    Resend,
    SendFrame,
    StartBackoff,
    StartTimer,
    Step,
    TimerFired,
)
from pyrsos.state.session import FrameNotSent, FrameReceived, FrameSent

SINGLE_OVERHEAD = SESSION_OVERHEAD + 3  # channel, record ID
FRAGMENT_OVERHEAD = SESSION_OVERHEAD + 7  # channel, record ID, index, count
MAX_OUTSTANDING = 256  # per channel (spec 7.2)
FRAGMENT_RETRIES = 6  # spec 7.6 simulation default: sends on the air without an ACK
LOCAL_FAILURES = 6  # bursts that never went on the air, counted apart (decision 0035)
ACK_INITIAL_MS, ACK_MIN_MS, ACK_MAX_MS, ACK_MAX_BACKOFF = 6_000, 3_000, 60_000, 6  # A.4
LOSS_STEP = 0.25  # decision 0107: each observation moves the loss estimate this far
SUSTAINED = 0.4  # decision 0107: loss this high (two timeouts in a row from none) is sustained
STRETCH = 3  # decision 0107: on a shared channel an ACK wait grows by up to STRETCH x L of itself
FRAMES_PER_BURST = 8  # the most a Pyrsos-SIM burst carries (A.1)
FRAMES_PER_POLL = 4  # decision 0124: parts between two POLLs where a burst carries fewer


def _polled(n: int, count: int, every: int) -> bool:
    """POLL on every ``every``-th frame of a retransmission and on its last one
    (decisions 0039, 0044, 0124)."""
    return n == count - 1 or n % every == every - 1


class Outcome(enum.Enum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    DELIVERY_UNKNOWN = "delivery_unknown"
    NOT_SENT = "not_sent"


@dataclass(frozen=True, slots=True)
class SenderConfig:
    session_id: int
    responder: bool  # this station's role: its DIR
    mtu: int  # largest frame on this session's link profile
    peer_max_record: int  # the peer's declared maximum record size (spec 6.3, 6.4)
    initial_credit: int  # the peer's credit from session setup
    retries: int = FRAGMENT_RETRIES
    frames_per_burst: int = FRAMES_PER_BURST  # the link profile's, as the adapter declares it
    local_failures: int = LOCAL_FAILURES
    ack_initial_ms: int = ACK_INITIAL_MS  # before a round trip was measured: the link profile's
    fragment_max: int | None = None  # the longest fragment frame, if shorter than the MTU
    packs: bool = False  # both stations take packed records (spec 5.6 bit 3)

    @property
    def poll_every(self) -> int:
        """The most parts between two POLLs: those of a burst, but where a burst
        carries few, as many as are worth an answer (decision 0124)."""
        return max(self.frames_per_burst, FRAMES_PER_POLL)


@dataclass(frozen=True, slots=True)
class Rtt:
    """The ACK timeout estimator of spec A.4, as an immutable value."""

    srtt: float | None = None
    rttvar: float = 0.0
    backoff: int = 0
    initial_ms: int = ACK_INITIAL_MS  # until the first sample

    def timeout_ms(self) -> int:
        base = self.initial_ms if self.srtt is None else self.srtt + 4 * self.rttvar
        return int(min(ACK_MAX_MS, max(ACK_MIN_MS, base) * 2**self.backoff))

    def sample(self, rtt_ms: int) -> Rtt:
        if self.srtt is None:
            return replace(self, srtt=float(rtt_ms), rttvar=rtt_ms / 2, backoff=0)
        rttvar = 0.75 * self.rttvar + 0.25 * abs(self.srtt - rtt_ms)
        srtt = 0.875 * self.srtt + 0.125 * rtt_ms
        return replace(self, srtt=srtt, rttvar=rttvar, backoff=0)

    def timed_out(self) -> Rtt:
        return replace(self, backoff=min(self.backoff + 1, ACK_MAX_BACKOFF))


@dataclass(frozen=True, slots=True)
class OutRecord:
    channel: int
    record_id: int
    parts: tuple[bytes, ...]  # one part: RECORD_SINGLE
    held: frozenset[int] = frozenset()
    queued: frozenset[int] = frozenset()  # handed to the runtime, not yet on the air
    on_air: frozenset[int] = frozenset()  # went on the air at least once
    started: frozenset[int] = frozenset()  # handed to the runtime at least once
    tries: tuple[int, ...] = ()  # per part: times on the air (delivery attempts)
    failures: tuple[int, ...] = ()  # per part: bursts that never went on the air
    received: bool = False
    retransmitted: bool = False  # Karn: no RTT sample once anything was resent
    polled_ms: int | None = None  # when the polled frame of the round went out
    polls: int = 0  # LINK_PROBE polls for the final status after RECEIVED
    cancelling: bool = False  # RECORD_CANCEL sent; waiting for the final answer
    cancels: int = 0  # RECORD_CANCEL frames sent
    expires_at_ms: int | None = None  # the application's deadline, if any
    awaiting: bool = False  # its delivery ACK timer runs and no entry has answered the round
    round_ms: int | None = None  # when its current delivery ACK wait started
    packed: bool = False  # ``parts`` are of the packed record (spec 7.2)

    @property
    def single(self) -> bool:
        return len(self.parts) == 1

    @property
    def may_have_left(self) -> bool:
        """True if any part went on the air, or is handed out and its outcome not
        known yet: the sender cannot tell a part still waiting in the runtime's
        queue from one already with the modem, so it counts both, and such a
        record may have reached the receiver. A part reported not sent no longer
        counts (decision 0072)."""
        return bool(self.on_air or self.queued)


@dataclass(frozen=True, slots=True)
class SenderState:
    records: Mapping[tuple[int, int], OutRecord] = field(
        default_factory=lambda: MappingProxyType({})
    )
    next_id: Mapping[int, int] = field(default_factory=lambda: MappingProxyType({}))
    credit: int = 0
    rtt: Rtt = Rtt()
    credit_seq: int | None = None  # sequence of the frame the credit came from
    credit_polls: int = 0  # LINK_PROBE polls while the credit is 0 (spec 7.7)
    since_poll: int = 0  # new parts handed out since the last polled one
    paused: bool = False  # the session is recovering: delivery timers wait (spec 8.3)
    loss: float = 0.0  # decision 0107: the session's own loss estimate, 0 to 1
    window: float | None = None  # decision 0107: congestion window on new parts; None: none
    shared: bool = False  # the runtime reports other stations' traffic on the channel
    decreased_ms: int | None = None  # when the window was last halved

    def outstanding(self, channel: int) -> int:
        return sum(1 for (ch, _) in self.records if ch == channel)

    def in_flight(self) -> int:
        """Parts handed out and not yet held, of records not yet RECEIVED; derived
        from the records each time, so nothing counts twice (decision 0107). A
        record being cancelled counts only the parts that went on the air: the rest
        are marked started only so that they never go out."""
        return sum(
            len((r.on_air if r.cancelling else r.started) - r.held)
            for r in self.records.values()
            if not r.received
        )

    def room(self) -> int | None:
        """New parts the congestion window lets start now; None: no window
        (decision 0107 point 3)."""
        if self.window is None:
            return None
        return max(0, math.floor(self.window) - self.in_flight())


# ------------------------------------------------------------------- events


@dataclass(frozen=True, slots=True)
class ChannelShared(Event):
    """The station hears other stations' traffic on its channel, or no longer
    does (decision 0107); sent by the runtime before timeouts and send reports."""

    active: bool


@dataclass(frozen=True, slots=True)
class SendRecord(Event):
    channel: int
    data: bytes
    expires_at_ms: int | None = None  # the application's expiry (spec 7.6, 7.9)


@dataclass(frozen=True, slots=True)
class CancelRecord(Event):
    """The application withdraws a record it sent (spec 7.6)."""

    channel: int
    record_id: int


@dataclass(frozen=True, slots=True)
class ChannelGone(Event):
    """The channel closed (spec 7.1, H02). ``withdrawn`` names the record parts the
    runtime took back from its queue before they reached the modem, as (record ID,
    part index): those never left. Every other part handed out may have."""

    number: int
    withdrawn: frozenset[tuple[int, int]] = frozenset()


# ------------------------------------------------------------------ actions


@dataclass(frozen=True, slots=True)
class RecordDone(Action):
    """A record's final outcome, for the application (spec 7.4 to 7.6)."""

    channel: int
    record_id: int
    outcome: Outcome
    reason: int | None = None


@dataclass(frozen=True, slots=True)
class LinkPaused(Event):
    """The session entered link recovery (spec 8.3): record state is kept, and the
    delivery timers (acknowledgement, final status, cancel, credit) stop, so an
    outage spends no retries. Expiry is the application's deadline and keeps
    running (decision 0072)."""


@dataclass(frozen=True, slots=True)
class LinkResumed(Event):
    """The session is connected again: the delivery timers start afresh, from the
    record state the resume probe brings back (spec 8.3 step 4)."""


@dataclass(frozen=True, slots=True)
class WithdrawQueued(Action):
    """Remove the record's frames still waiting in the transmit queue: it is
    cancelled, and they would only waste airtime (decision 0042)."""

    channel: int
    record_id: int


@dataclass(frozen=True, slots=True)
class PollPeer(Action):
    """Ask the session to send a polled LINK_PROBE: a record is RECEIVED and its
    final status is due (spec 7.6)."""


@dataclass(frozen=True, slots=True)
class RecordRefused(Action):
    """``SendRecord`` could not start: too large for the peer, or 256 records
    already outstanding on the channel. Nothing was numbered or sent."""

    channel: int
    why: str


# -------------------------------------------------------------- the machine


def _timer(channel: int, record_id: int) -> str:
    return f"ack:{channel}:{record_id}"


def _final_timer(channel: int, record_id: int) -> str:
    return f"final:{channel}:{record_id}"


def _named(kind: str, record: OutRecord) -> str:
    return f"{kind}:{record.channel}:{record.record_id}"


def _delivery_timer(name: str) -> bool:
    return name == "credit" or name.startswith(("ack:", "final:", "cancel:"))


@dataclass(frozen=True, slots=True)
class RecordSender:
    config: SenderConfig

    def initial(self) -> SenderState:
        rtt = Rtt(initial_ms=self.config.ack_initial_ms)
        return SenderState(credit=self.config.initial_credit, rtt=rtt)

    def step(self, state: SenderState, event: Event, now_ms: int) -> Step[SenderState]:
        out = self._dispatch(state, event, now_ms)
        if out.state.window is None or out.state.paused:
            return out
        # With a window, room for new parts opens whenever a part leaves the count,
        # including when a record ends without an ACK: start what now fits, so a
        # waiting record is never left behind (decision 0107 point 3).
        more = self._send_new(out.state, now_ms)
        return Step(more.state, (*out.actions, *more.actions))

    def _dispatch(self, state: SenderState, event: Event, now_ms: int) -> Step[SenderState]:
        if isinstance(event, ChannelShared):
            shared = event.active
            return Step(state if state.shared is shared else replace(state, shared=shared))
        if isinstance(event, LinkPaused):
            return self._pause(state)
        if isinstance(event, LinkResumed):
            return self._resume(state, now_ms)
        if state.paused and isinstance(event, TimerFired) and _delivery_timer(event.name):
            return Step(state)  # cancelled when the link paused; a late firing waits too
        if isinstance(event, SendRecord):
            return self._new(state, event, now_ms)
        if isinstance(event, FrameSent) and event.frame is not None:
            return self._on_air(state, event.frame, now_ms)
        if isinstance(event, FrameNotSent):
            return self._not_sent(state, event.frame, now_ms)
        if isinstance(event, FrameReceived) and isinstance(event.frame.body, RecordAck):
            return self._ack(state, event.frame, now_ms)
        if isinstance(event, FrameReceived) and isinstance(event.frame.body, LinkProbeReply):
            return self._probe_reply(state, event.frame, now_ms)
        if isinstance(event, TimerFired) and event.name == "credit":
            return self._credit_due(state, now_ms)
        if isinstance(event, TimerFired) and event.name.startswith("ack:"):
            return self._timeout(state, event.name, now_ms)
        if isinstance(event, TimerFired) and event.name.startswith("final:"):
            return self._final_due(state, event.name, now_ms)
        if isinstance(event, CancelRecord):
            record = state.records.get((event.channel, event.record_id))
            return Step(state) if record is None else self._cancel(state, record, now_ms)
        if isinstance(event, TimerFired) and event.name.startswith("expire:"):
            return self._expired(state, event.name, now_ms)
        if isinstance(event, TimerFired) and event.name.startswith("cancel:"):
            return self._cancel_due(state, event.name, now_ms)
        if isinstance(event, ChannelGone):
            return self._channel_gone(state, event.number, event.withdrawn)
        if isinstance(event, SessionEnding):
            return self._end(state, lambda r: True, None, None)
        return Step(state)

    # ------------------------------------------------------------ helpers

    def split(self, data: bytes) -> tuple[bytes, ...]:
        """Spec 7.2: RECORD_SINGLE if it fits the MTU, otherwise fragments that
        fill the MTU except the last, or what the link carries best (decision 0137)."""
        if SINGLE_OVERHEAD + len(data) <= self.config.mtu:
            return (data,)
        size = (self.config.fragment_max or self.config.mtu) - FRAGMENT_OVERHEAD
        return tuple(data[i : i + size] for i in range(0, len(data), size))

    def _frame(self, record: OutRecord, index: int, poll: bool) -> SendFrame:
        cfg = self.config
        body: Body
        if record.single:
            ftype = FrameType.RECORD_SINGLE
            body = RecordSingle(record.channel, record.record_id, record.parts[0])
        else:
            ftype = FrameType.RECORD_FRAGMENT
            count = len(record.parts)
            body = RecordFragment(
                record.channel, record.record_id, index, count, record.parts[index]
            )
        header = SessionHeader(ftype, cfg.session_id, 0, cfg.responder, poll, record.packed)
        # Data goes in the link's data mode, and never after the record's expiry.
        return SendFrame(Frame(header, body), robust=False, not_after_ms=record.expires_at_ms)

    def _answered(self, state: SenderState) -> SenderState:
        """A record's round was answered: the loss estimate falls, and an open
        window grows by 1/W, lifted at the peer's initial credit (decision 0107)."""
        state = replace(state, loss=state.loss * (1 - LOSS_STEP))
        if state.window is None:
            return state
        grown = state.window + 1 / state.window
        return replace(state, window=None if grown >= self.config.initial_credit else grown)

    @staticmethod
    def _ack_wait(state: SenderState, record: OutRecord, now_ms: int) -> Action:
        """The delivery ACK timer of a round: the A.4 wait, on a shared channel
        stretched at random by up to STRETCH x L of itself, L read now (decision 0107)."""
        name = _timer(record.channel, record.record_id)
        base = state.rtt.timeout_ms()
        jitter = int(STRETCH * state.loss * base) if state.shared else 0
        if jitter <= 0:
            return StartTimer(name, now_ms + base)
        return StartBackoff(name, base, jitter)

    @staticmethod
    def _with(state: SenderState, record: OutRecord) -> SenderState:
        key = (record.channel, record.record_id)
        return replace(state, records=MappingProxyType({**state.records, key: record}))

    @staticmethod
    def _without(state: SenderState, record: OutRecord) -> SenderState:
        key = (record.channel, record.record_id)
        return replace(
            state, records=MappingProxyType({k: v for k, v in state.records.items() if k != key})
        )

    @staticmethod
    def _locate(frame: Frame) -> tuple[int, int, int] | None:
        body = frame.body
        if isinstance(body, RecordSingle):
            return body.channel, body.record_id, 0
        if isinstance(body, RecordFragment):
            return body.channel, body.record_id, body.index
        return None

    # ------------------------------------------------------------- sending

    def _new(self, state: SenderState, event: SendRecord, now_ms: int) -> Step[SenderState]:
        if not 1 <= len(event.data) <= self.config.peer_max_record:
            return Step(state, (RecordRefused(event.channel, "size"),))
        if state.outstanding(event.channel) >= MAX_OUTSTANDING:
            return Step(state, (RecordRefused(event.channel, "outstanding"),))
        if event.expires_at_ms is not None and event.expires_at_ms <= now_ms:
            # Already past its deadline: refused before it is numbered or queued, so
            # no frame of it can reach the radio (decision 0072).
            return Step(state, (RecordRefused(event.channel, "expired"),))
        record_id = state.next_id.get(event.channel, 0)
        shorter = packed(event.data) if self.config.packs else None
        parts = self.split(event.data if shorter is None else shorter)
        zeros = (0,) * len(parts)
        record = OutRecord(
            event.channel,
            record_id,
            parts,
            tries=zeros,
            failures=zeros,
            expires_at_ms=event.expires_at_ms,
            packed=shorter is not None,
        )
        next_ids = MappingProxyType({**state.next_id, event.channel: (record_id + 1) & 0xFFFF})
        step = self._send_new(replace(self._with(state, record), next_id=next_ids), now_ms)
        if event.expires_at_ms is None:
            return step
        expiry = StartTimer(_named("expire", record), event.expires_at_ms)
        return Step(step.state, (expiry, *step.actions))

    def _send_new(self, state: SenderState, now_ms: int) -> Step[SenderState]:
        """New fragments, oldest record first, within the credit (spec 7.7);
        POLL on the last frame sent."""
        frames: list[tuple[OutRecord, int]] = []
        credit = state.credit
        # Hand the runtime only the new parts up to a POLL at a time: a short
        # queue lets retransmissions and ACKs go out without waiting behind new
        # data (decision 0040). More follow as these go on the air.
        every = self.config.poll_every
        room = every - sum(len(r.queued) for r in state.records.values())
        window_room = state.room()  # decision 0107 point 3
        allowed = room if window_room is None else window_room
        for key in sorted(state.records, key=lambda k: (k[0], k[1])):
            record = state.records[key]
            fresh = [i for i in range(len(record.parts)) if i not in record.started]
            take = fresh[: max(0, min(credit, room, allowed))]
            credit -= len(take)
            room -= len(take)
            allowed -= len(take)
            frames += [(record, i) for i in take]
        if not frames:
            if self._waiting_for_credit(state) and state.credit_polls == 0:
                # Spec 7.7: credit 0 means the receiver is busy; probe for it.
                first = StartTimer("credit", now_ms + state.rtt.timeout_ms())
                return Step(replace(state, credit_polls=1), (first,))
            return Step(state)
        new = replace(state, credit=credit, credit_polls=0)
        # POLL on the last new part while nothing more is ready to follow it
        # (decision 0040).
        more_waiting = any(
            len(r.started)
            + sum(
                1 for rec, _ in frames if rec.record_id == r.record_id and rec.channel == r.channel
            )
            < len(r.parts)
            for r in state.records.values()
        )
        since = state.since_poll
        actions: list[Action] = []
        for n, (record, index) in enumerate(frames):
            current = new.records[(record.channel, record.record_id)]
            current = replace(
                current,
                queued=current.queued | {index},
                started=current.started | {index},
            )
            new = self._with(new, current)
            since += 1
            last = n == len(frames) - 1
            # POLL every so many parts, at the end of each record, and on the last part
            # when nothing more follows: a short record is answered at once,
            # not after a long train of bulk data (decision 0044).
            record_end = index == len(current.parts) - 1
            poll = since >= every or record_end or (last and not more_waiting)
            if poll:
                since = 0
            actions.append(self._frame(current, index, poll=poll))
        return Step(replace(new, since_poll=since), tuple(actions))

    def _on_air(self, state: SenderState, frame: Frame, now_ms: int) -> Step[SenderState]:
        where = self._locate(frame)
        if where is None:
            return Step(state)
        channel, record_id, index = where
        record = state.records.get((channel, record_id))
        if record is None:
            return Step(state)
        tries = tuple(t + 1 if i == index else t for i, t in enumerate(record.tries))
        record = replace(
            record, queued=record.queued - {index}, on_air=record.on_air | {index}, tries=tries
        )
        if record.queued or record.received:
            return self._send_new(self._with(state, record), now_ms)
        # Nothing of the record waits in the queue any more: its round is on the
        # air and the ACK wait begins, in whatever order its parts went out
        # (decisions 0039, 0045). One ACK answers every record of a round.
        record = replace(record, polled_ms=now_ms, awaiting=True, round_ms=now_ms)
        timer = self._ack_wait(state, record, now_ms)
        more = self._send_new(self._with(state, record), now_ms)
        return Step(more.state, (timer, *more.actions))

    def _not_sent(self, state: SenderState, frame: Frame, now_ms: int) -> Step[SenderState]:
        where = self._locate(frame)
        if where is None:
            return Step(state)
        channel, record_id, index = where
        record = state.records.get((channel, record_id))
        if record is None:
            return Step(state)
        if record.cancelling:
            # Spec 7.6: a record being cancelled sends no more fragments; one that
            # was with the modem when the cancel came is simply let go (decision 0071).
            return Step(self._with(state, replace(record, queued=record.queued - {index})))
        if index in record.held or record.received:
            # Nothing to send again, but it no longer waits in the queue: if it was
            # the last one there, the record's round is complete (decision 0045).
            record = replace(record, queued=record.queued - {index})
            if record.queued or record.received:
                return Step(self._with(state, record))
            record = replace(record, awaiting=True, round_ms=now_ms)
            return Step(self._with(state, record), (self._ack_wait(state, record, now_ms),))
        failures = tuple(f + 1 if i == index else f for i, f in enumerate(record.failures))
        record = replace(record, queued=record.queued - {index}, failures=failures)
        if failures[index] > self.config.local_failures:
            return self._finish(state, record, self._exhausted(record), None)
        return self._queue_again(self._with(state, record), record, [index], delivery=False)

    def _resend(
        self, state: SenderState, record: OutRecord, indexes: list[int]
    ) -> Step[SenderState]:
        """After an ACK timeout: parts sent 1 + retries times without being held
        end the record (spec 7.6); the others go again."""
        if any(record.tries[i] > self.config.retries for i in indexes):
            return self._finish(state, record, self._exhausted(record), None)
        return self._queue_again(state, record, indexes, delivery=True)

    def _queue_again(
        self, state: SenderState, record: OutRecord, indexes: list[int], delivery: bool
    ) -> Step[SenderState]:
        """New frames for parts started before; no credit used (spec 7.7). Only a
        delivery retry makes the next round trip ambiguous (Karn)."""
        record = replace(
            record,
            queued=record.queued | set(indexes),
            retransmitted=record.retransmitted or delivery,
        )
        frames = [
            Resend(
                self._frame(record, i, poll=_polled(n, len(indexes), self.config.poll_every)).frame,
                robust=False,
                not_after_ms=record.expires_at_ms,
            )
            for n, i in enumerate(indexes)
        ]
        return Step(self._with(state, record), tuple(frames))

    @staticmethod
    def _exhausted(record: OutRecord) -> Outcome:
        return Outcome.DELIVERY_UNKNOWN if record.may_have_left else Outcome.NOT_SENT

    # --------------------------------------------------------- acknowledgement

    def _ack(self, state: SenderState, frame: Frame, now_ms: int) -> Step[SenderState]:
        h, body = frame.header, frame.body
        assert isinstance(body, RecordAck)
        if not isinstance(h, SessionHeader) or h.session_id != self.config.session_id:
            return Step(state)
        if h.dir_responder is self.config.responder:
            return Step(state)  # our own direction
        state = self._credit(state, h.sequence, body.credit)
        actions: list[Action] = []
        for entry in body.entries:
            record = state.records.get((entry.channel, entry.record_id))
            if record is None:
                continue
            if record.polled_ms is not None and not record.retransmitted:  # Karn
                state = replace(state, rtt=state.rtt.sample(now_ms - record.polled_ms))
                record = replace(record, polled_ms=None)
                state = self._with(state, record)
            if record.awaiting:  # the first entry answering this round (decision 0107)
                record = replace(record, awaiting=False)
                state = self._with(self._answered(state), record)
            step = self._entry(state, record, entry, now_ms)
            state, actions = step.state, [*actions, *step.actions]
        more = self._send_new(state, now_ms)  # credit may have opened
        return Step(more.state, (*actions, *more.actions))

    # ------------------------------------------------------------- credit

    @staticmethod
    def _credit(state: SenderState, sequence: int, credit: int) -> SenderState:
        """Spec 7.7: the credit of the frame with the newest sequence number wins,
        whatever order frames arrive in (decision 0040)."""
        if (
            state.credit_seq is not None
            and not 0 < (sequence - state.credit_seq) % 0x10000 < 0x8000
        ):
            return state  # an older advertisement, arriving late
        return replace(state, credit=credit, credit_seq=sequence)

    def _probe_reply(self, state: SenderState, frame: Frame, now_ms: int) -> Step[SenderState]:
        h, body = frame.header, frame.body
        assert isinstance(body, LinkProbeReply)
        if not isinstance(h, SessionHeader) or h.session_id != self.config.session_id:
            return Step(state)
        if h.dir_responder is self.config.responder:
            return Step(state)
        return self._send_new(self._credit(state, h.sequence, body.credit), now_ms)

    def _waiting_for_credit(self, state: SenderState) -> bool:
        return state.credit <= 0 and any(
            len(r.started) < len(r.parts) for r in state.records.values()
        )

    def _credit_due(self, state: SenderState, now_ms: int) -> Step[SenderState]:
        """Credit 0 with data waiting: probe at backoff until credit reopens (7.7)."""
        if not self._waiting_for_credit(state):
            return Step(replace(state, credit_polls=0))
        polls = state.credit_polls + 1
        wait = min(ACK_MAX_MS, state.rtt.timeout_ms() * 2 ** min(polls, ACK_MAX_BACKOFF))
        return Step(
            replace(state, credit_polls=polls), (PollPeer(), StartTimer("credit", now_ms + wait))
        )

    def _entry(
        self, state: SenderState, record: OutRecord, entry: object, now_ms: int
    ) -> Step[SenderState]:
        if isinstance(entry, AckAccepted):
            return self._finish(state, record, Outcome.ACCEPTED, None)
        if isinstance(entry, AckRejected):
            return self._finish(state, record, Outcome.REJECTED, entry.reason)
        if record.cancelling:
            return Step(state)  # only ACCEPTED or REJECTED answers a RECORD_CANCEL
        if isinstance(entry, AckReceived):
            if record.received:
                return Step(state)  # already waiting for the final status
            received = replace(record, received=True, held=frozenset(range(len(record.parts))))
            # Spec 7.6: no more fragments; wait for ACCEPTED or REJECTED, polling if due.
            wait = StartTimer(
                _final_timer(record.channel, record.record_id), now_ms + state.rtt.timeout_ms()
            )
            return Step(
                self._with(state, received),
                (CancelTimer(_timer(record.channel, record.record_id)), wait),
            )
        if isinstance(entry, AckPartial):
            held = entry.held()
            if record.single or any(i >= len(record.parts) for i in held):
                return Step(state)  # spec 7.4: such an entry is ignored
            record = replace(record, held=record.held | set(held))
            return Step(self._with(state, record))
        return Step(state)  # pragma: no cover - the four entry types are exhaustive

    def _timeout(self, state: SenderState, name: str, now_ms: int) -> Step[SenderState]:
        _, channel_text, record_text = name.split(":")
        record = state.records.get((int(channel_text), int(record_text)))
        if record is None or record.received or record.cancelling:
            return Step(state)
        state = replace(state, rtt=state.rtt.timed_out())
        missing = [
            i for i in sorted(record.on_air) if i not in record.held and i not in record.queued
        ]
        if not missing:
            return Step(state)
        # The sender acts on this timeout: its feedback is missing (decision 0107 points 1, 3).
        state = replace(state, loss=state.loss + (1 - state.loss) * LOSS_STEP)
        new_episode = state.decreased_ms is None or (
            record.round_ms is not None and record.round_ms > state.decreased_ms
        )
        congested = state.shared and state.loss >= SUSTAINED
        if new_episode and congested:
            flight = state.in_flight()
            current = flight if state.window is None else min(math.floor(state.window), flight)
            state = replace(state, window=float(max(1, current // 2)), decreased_ms=now_ms)
        record = replace(record, awaiting=False)
        return self._resend(self._with(state, record), record, missing)

    # ------------------------------------------------- cancel and expiry

    def _cancel(self, state: SenderState, record: OutRecord, now_ms: int) -> Step[SenderState]:
        """Spec 7.6: stop sending the record. Never started: it ends here, not sent.
        Otherwise RECORD_CANCEL, polled, until ACCEPTED or REJECTED answers it."""
        if record.cancelling:
            return Step(state)
        if not record.started:
            return self._finish(state, record, Outcome.NOT_SENT, None)
        record = replace(
            record,
            cancelling=True,
            started=frozenset(range(len(record.parts))),
            queued=frozenset(),
            awaiting=False,  # its delivery wait ends here: no entry answers it (0107)
            polled_ms=None,  # and the answer to the cancel is no round trip of the data
        )
        state = self._with(state, record)
        timers = (CancelTimer(_named("ack", record)), CancelTimer(_named("final", record)))
        withdraw = WithdrawQueued(record.channel, record.record_id)
        step = self._send_cancel(state, record, now_ms)
        return Step(step.state, (*timers, withdraw, *step.actions))

    def _send_cancel(self, state: SenderState, record: OutRecord, now_ms: int) -> Step[SenderState]:
        cfg = self.config
        header = SessionHeader(FrameType.RECORD_CANCEL, cfg.session_id, 0, cfg.responder, True)
        frame = Resend(Frame(header, RecordCancel(record.channel, record.record_id)))
        record = replace(record, cancels=record.cancels + 1)
        wait = min(ACK_MAX_MS, state.rtt.timeout_ms() * 2 ** (record.cancels - 1))
        timer = StartTimer(_named("cancel", record), now_ms + wait)
        return Step(self._with(state, record), (frame, timer))

    def _cancel_due(self, state: SenderState, name: str, now_ms: int) -> Step[SenderState]:
        _, channel_text, record_text = name.split(":")
        record = state.records.get((int(channel_text), int(record_text)))
        if record is None or not record.cancelling:
            return Step(state)
        if record.cancels > self.config.retries:
            return self._finish(state, record, Outcome.DELIVERY_UNKNOWN, None)
        return self._send_cancel(state, record, now_ms)

    def _expired(self, state: SenderState, name: str, now_ms: int) -> Step[SenderState]:
        """Spec 7.9: the application's expiry passed; the record is cancelled."""
        _, channel_text, record_text = name.split(":")
        record = state.records.get((int(channel_text), int(record_text)))
        return Step(state) if record is None else self._cancel(state, record, now_ms)

    # -------------------------------------------------------------- endings

    def _finish(
        self, state: SenderState, record: OutRecord, outcome: Outcome, reason: int | None
    ) -> Step[SenderState]:
        """Ends a record: its timers stop, and every frame of it still waiting for
        the channel is withdrawn, so nothing of a finished record reaches the radio
        whatever ended it (decision 0072). A frame already with the modem finishes;
        its outcome then finds no record and changes nothing."""
        done = RecordDone(record.channel, record.record_id, outcome, reason)
        timers = tuple(
            CancelTimer(_named(kind, record)) for kind in ("ack", "final", "cancel", "expire")
        )
        withdraw = (WithdrawQueued(record.channel, record.record_id),) if record.queued else ()
        return Step(self._without(state, record), (*timers, *withdraw, done))

    def _channel_gone(
        self, state: SenderState, number: int, withdrawn: frozenset[tuple[int, int]]
    ) -> Step[SenderState]:
        """The channel closed (spec 7.1, revision 12): a record of which nothing
        reached the modem ends REJECTED 0x03; one with any part on the air, or with
        the modem and its outcome not yet known, ends DELIVERY_UNKNOWN, because the
        receiver may already have accepted it, and an acceptance is never undone by
        a close (decision 0072). Parts the runtime withdrew from its queue never
        left, so they do not count; the boundary is then exact (decision 0074). The
        channel's numbering ends with it: a new channel on the number starts at
        record ID 0 (spec 7.2)."""
        actions: list[Action] = []
        for key in sorted(state.records):
            record = state.records[key]
            if record.channel != number:
                continue
            back = frozenset(i for r, i in withdrawn if r == record.record_id)
            record = replace(record, queued=record.queued - back)
            state = self._with(state, record)
            if record.may_have_left:
                step = self._finish(state, record, Outcome.DELIVERY_UNKNOWN, None)
            else:
                step = self._finish(state, record, Outcome.REJECTED, 0x03)
            state, actions = step.state, [*actions, *step.actions]
        next_ids = MappingProxyType({k: v for k, v in state.next_id.items() if k != number})
        return Step(replace(state, next_id=next_ids), tuple(actions))

    def _pause(self, state: SenderState) -> Step[SenderState]:
        if state.paused:
            return Step(state)
        names = [
            n
            for r in state.records.values()
            for n in (_named("ack", r), _named("final", r), _named("cancel", r))
        ]
        return Step(replace(state, paused=True), tuple(CancelTimer(n) for n in [*names, "credit"]))

    def _resume(self, state: SenderState, now_ms: int) -> Step[SenderState]:
        """Each record's delivery timer starts afresh, with the retries and polls it
        had already spent and nothing more."""
        if not state.paused:
            return Step(state)
        state = replace(state, paused=False)
        wait = state.rtt.timeout_ms()
        timers: list[Action] = []
        for record in list(state.records.values()):
            if record.cancelling:
                timers.append(StartTimer(_named("cancel", record), now_ms + wait))
            elif record.received:
                timers.append(StartTimer(_named("final", record), now_ms + wait))
            elif record.on_air - record.held:
                # A delivery wait starting afresh, paced like any other (decision 0107).
                record = replace(record, awaiting=True, round_ms=now_ms)
                state = self._with(state, record)
                timers.append(self._ack_wait(state, record, now_ms))
        if self._waiting_for_credit(state):
            timers.append(StartTimer("credit", now_ms + wait))
        return Step(state, tuple(timers))

    def _final_due(self, state: SenderState, name: str, now_ms: int) -> Step[SenderState]:
        """RECEIVED, and no final status yet: poll with a LINK_PROBE, each wait
        twice the last, at most ``retries`` times (spec 7.6, decision 0038)."""
        _, channel_text, record_text = name.split(":")
        record = state.records.get((int(channel_text), int(record_text)))
        if record is None or not record.received or record.cancelling:
            return Step(state)
        if record.polls >= self.config.retries:
            return self._finish(state, record, Outcome.DELIVERY_UNKNOWN, None)
        record = replace(record, polls=record.polls + 1)
        wait = min(ACK_MAX_MS, state.rtt.timeout_ms() * 2**record.polls)
        timer = StartTimer(name, now_ms + wait)
        return Step(self._with(state, record), (PollPeer(), timer))

    def _end(
        self,
        state: SenderState,
        which: Callable[[OutRecord], bool],
        outcome: Outcome | None,
        reason: int | None,
    ) -> Step[SenderState]:
        actions: list[Action] = []
        for key in sorted(state.records):
            record = state.records[key]
            if not which(record):
                continue
            result = outcome if outcome is not None else self._exhausted(record)
            step = self._finish(state, record, result, reason)
            state, actions = step.state, [*actions, *step.actions]
        return Step(state, tuple(actions))
