# SPDX-License-Identifier: AGPL-3.0-or-later
"""Record receiver of one session (spec 7.2, 7.3; T4.2).

The receiver reassembles records from RECORD_SINGLE and RECORD_FRAGMENT
frames in any order, keeps its limits (incomplete records and reassembly
bytes per session, the peer's records never above this station's maximum
record size), and decides for each record ID whether it is new, in progress,
already finished, a protocol violation or stale. It hands each complete record
to the application once (``RecordComplete``) and remembers the final status of
at least the 256 most recently finished records per channel, so a
retransmission or poll after a lost ACK gets the same answer and never a
second delivery.

The record-ID window follows spec 7.2 with one clarification (decision
0037): IDs up to 256 behind the newest that were never seen are new records,
not stale ones, so records whose frames arrive out of order are accepted.
"""

from __future__ import annotations

import enum
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType

from pyrsos.codec import Frame, SessionHeader
from pyrsos.codec.constants import SESSION_OVERHEAD
from pyrsos.codec.frames import (
    AckAccepted,
    AckPartial,
    AckReceived,
    AckRejected,
    LinkProbe,
    LinkProbeReply,
    RecordAck,
    RecordAckEntry,
    RecordCancel,
    RecordFragment,
    RecordSingle,
)
from pyrsos.codec.packing import TooLong, Unreadable, unpacked
from pyrsos.codec.registry import ErrorCode, FrameType
from pyrsos.state.channels import SessionEnding
from pyrsos.state.interface import Action, CancelTimer, Event, StartTimer, Step, TimerFired
from pyrsos.state.records import ChannelGone
from pyrsos.state.session import DuplicateReceived, FrameReceived, FrameSent

WINDOW = 256  # record IDs (spec 7.2)
COMPLETED_CACHE = 256  # finished record IDs remembered per channel (spec 7.3)
MAX_INCOMPLETE = 8  # spec 7.3 simulation default, per session
REASSEMBLY_BYTES = 256 * 1024  # spec 7.3 simulation default, per session
INCOMPLETE_EXPIRY_MS = 300_000  # spec 7.3: without progress
APPLICATION_TIMEOUT_MS = 30_000  # spec 7.5 simulation default

REJECT_TOO_LARGE = 0x01
REJECT_INCONSISTENT = 0x02
REJECT_CHANNEL_CLOSED = 0x03
REJECT_RESOURCES = 0x84  # retryable
REJECT_CANCELLED = 0x05
ACK_ENTRIES = 16  # per RECORD_ACK (spec 7.4)
BITMAP_BYTES = 32  # largest PARTIAL bitmap: 256 fragments from its base
RECENT_FINAL_MS = 300_000  # final statuses repeated in answer to a probe (decision 0038)
FRAGMENT_OVERHEAD = SESSION_OVERHEAD + 7


class Status(enum.Enum):
    RECEIVED = 1  # complete, with the application
    ACCEPTED = 2
    REJECTED = 3


@dataclass(frozen=True, slots=True)
class Final:
    status: Status
    reason: int | None = None
    size: int = field(default=0, compare=False)  # bytes held while RECEIVED


@dataclass(frozen=True, slots=True)
class Partial:
    count: int
    parts: Mapping[int, bytes]
    size: int  # fragment bytes held
    touched_ms: int  # last progress
    packed: bool = False  # as every fragment of the record says


@dataclass(frozen=True, slots=True)
class ChannelRecords:
    newest: int | None = None
    seen: frozenset[int] = frozenset()  # IDs within the window seen at least once
    partial: Mapping[int, Partial] = field(default_factory=lambda: MappingProxyType({}))
    finished: Mapping[int, Final] = field(default_factory=lambda: MappingProxyType({}))
    order: tuple[int, ...] = ()  # finished IDs, oldest first, for the cache bound


@dataclass(frozen=True, slots=True)
class ReceiverConfig:
    session_id: int
    responder: bool  # this station's role; frames come with the other DIR
    max_record: int  # this station's declared maximum record size (spec 6.3, 6.4)
    mtu: int = 256
    max_incomplete: int = MAX_INCOMPLETE
    reassembly_bytes: int = REASSEMBLY_BYTES
    expiry_ms: int = INCOMPLETE_EXPIRY_MS
    application_timeout_ms: int = APPLICATION_TIMEOUT_MS
    initial_credit: int = 64  # this station's credit as advertised in session setup


@dataclass(frozen=True, slots=True)
class ReceiverState:
    channels: Mapping[int, ChannelRecords] = field(default_factory=lambda: MappingProxyType({}))
    open: frozenset[int] = frozenset()
    held_bytes: int = 0  # incomplete fragments plus complete records the application holds
    # Record status changes not yet reported on the air, newest first (spec 7.4).
    changed: tuple[tuple[int, int], ...] = ()
    # When each recent ACCEPTED or REJECTED was decided, to repeat it to a probe.
    finals: Mapping[tuple[int, int], int] = field(default_factory=lambda: MappingProxyType({}))
    advertised: int | None = None  # the credit last on the air; None: the one from setup
    used: int = 0  # new fragments taken since that advertisement

    def records(self, channel: int) -> ChannelRecords:
        return self.channels.get(channel, ChannelRecords())

    def incomplete(self) -> int:
        return sum(len(c.partial) for c in self.channels.values())

    def status(self, channel: int, record_id: int) -> Final | frozenset[int] | None:
        """The final status, the held fragment indexes while incomplete, or None."""
        records = self.records(channel)
        if record_id in records.finished:
            return records.finished[record_id]
        partial = records.partial.get(record_id)
        return None if partial is None else frozenset(partial.parts)


# ------------------------------------------------------------------- events


@dataclass(frozen=True, slots=True)
class ChannelUp(Event):
    number: int


@dataclass(frozen=True, slots=True)
class AppAnswer(Event):
    """The channel's application accepted or rejected a complete record (spec 7.5)."""

    channel: int
    record_id: int
    accepted: bool
    reason: int | None = None  # for a rejection


# ------------------------------------------------------------------ actions


@dataclass(frozen=True, slots=True)
class RecordComplete(Action):
    """A whole record for the channel's application, handed over once (spec 7.5)."""

    channel: int
    record_id: int
    data: bytes


@dataclass(frozen=True, slots=True)
class Acknowledge(Action):
    """The session's RECORD_ACK frames as of now. They replace any of the
    session's RECORD_ACKs still waiting in the queue, so the newest state rides
    the next burst (spec 7.9 piggybacking, decision 0038)."""

    frames: tuple[Frame, ...]


@dataclass(frozen=True, slots=True)
class RecordWithdrawn(Action):
    """The sender cancelled a record the application held but had not yet
    answered (spec 7.6): the application lets it go; a later answer is ignored."""

    channel: int
    record_id: int


@dataclass(frozen=True, slots=True)
class RaiseError(Action):
    """A frame of this session needs an ERROR (spec 8.6), e.g. 0x0005."""

    header: SessionHeader
    code: int


# -------------------------------------------------------------- the machine


def _timer(channel: int, record_id: int) -> str:
    return f"reassembly:{channel}:{record_id}"


def _settled(records: ChannelRecords, finals: Mapping[int, Final]) -> ChannelRecords:
    """``records`` with ``finals`` recorded, newest last. The finished cache keeps
    the newest COMPLETED_CACHE entries; only final statuses (ACCEPTED, REJECTED) are
    forgotten beyond it, never a record still with the application (RECEIVED),
    whose answer or timeout must still find it and release its bytes. Those are
    bounded by the reassembly budget (decision 0072)."""
    finished = {**records.finished, **finals}
    order = [r for r in records.order if r not in finals] + list(finals)
    excess = len(order) - COMPLETED_CACHE
    if excess > 0:
        forgotten = {
            r for r in [r for r in order if finished[r].status is not Status.RECEIVED][:excess]
        }
        for r in forgotten:
            del finished[r]
        order = [r for r in order if r not in forgotten]
    return replace(records, finished=MappingProxyType(finished), order=tuple(order))


def _app_timer(channel: int, record_id: int) -> str:
    return f"application:{channel}:{record_id}"


@dataclass(frozen=True, slots=True)
class RecordReceiver:
    config: ReceiverConfig

    def step(self, state: ReceiverState, event: Event, now_ms: int) -> Step[ReceiverState]:
        if isinstance(event, FrameReceived):
            return self._frame(state, event.frame, now_ms)
        if isinstance(event, DuplicateReceived):
            return self._duplicate(state, event.frame, now_ms)
        if isinstance(event, FrameSent) and event.frame is not None:
            return self._ack_sent(state, event.frame)
        if isinstance(event, AppAnswer):
            return self._answer(state, event, now_ms)
        if isinstance(event, ChannelUp):
            return Step(replace(state, open=state.open | {event.number}))
        if isinstance(event, ChannelGone):
            return self._channel_gone(state, event.number)
        if isinstance(event, TimerFired) and event.name.startswith("reassembly:"):
            return self._expired(state, event.name, now_ms)
        if isinstance(event, TimerFired) and event.name.startswith("application:"):
            # Spec 7.5: no answer in time; the transport rejects with 0x84.
            _, channel_text, record_text = event.name.split(":")
            timeout = AppAnswer(int(channel_text), int(record_text), False, REJECT_RESOURCES)
            return self._answer(state, timeout, now_ms)
        if isinstance(event, SessionEnding):
            # Spec 7.3: custody is session-scoped; incomplete records are discarded.
            timers = tuple(
                CancelTimer(_timer(ch, rid))
                for ch, c in state.channels.items()
                for rid in c.partial
            )
            return Step(ReceiverState(), timers)
        return Step(state)

    # -------------------------------------------------------------- helpers

    @staticmethod
    def _put(state: ReceiverState, channel: int, records: ChannelRecords) -> ReceiverState:
        return replace(state, channels=MappingProxyType({**state.channels, channel: records}))

    @staticmethod
    def _changed(state: ReceiverState, channel: int, record_id: int) -> ReceiverState:
        key = (channel, record_id)
        return replace(state, changed=(key, *(k for k in state.changed if k != key)))

    def _finish(
        self, state: ReceiverState, channel: int, record_id: int, final: Final, freed: int
    ) -> ReceiverState:
        """Ends a record's reassembly with ``final`` and releases ``freed`` bytes."""
        records = state.records(channel)
        partial = {k: v for k, v in records.partial.items() if k != record_id}
        records = _settled(replace(records, partial=MappingProxyType(partial)), {record_id: final})
        state = replace(self._put(state, channel, records), held_bytes=state.held_bytes - freed)
        return self._changed(state, channel, record_id)

    # --------------------------------------------------------------- frames

    def _frame(self, state: ReceiverState, frame: Frame, now_ms: int) -> Step[ReceiverState]:
        h, body = frame.header, frame.body
        if not isinstance(h, SessionHeader) or h.session_id != self.config.session_id:
            return Step(state)
        if h.dir_responder is not self.config.responder and isinstance(body, LinkProbe):
            return self._probed(state, now_ms)
        if h.dir_responder is not self.config.responder and isinstance(body, RecordCancel):
            return self._cancelled(state, h, body, now_ms)
        step = self._record_frame(state, frame, now_ms)
        from_peer = h.dir_responder is not self.config.responder
        if from_peer and h.poll and isinstance(body, RecordSingle | RecordFragment):
            # Spec 7.4: a polled record frame MUST be answered with a RECORD_ACK.
            ack = self._acknowledge(step.state, step.state.changed, now_ms)
            return Step(ack.state, (*step.actions, *ack.actions))
        return step

    def _duplicate(self, state: ReceiverState, frame: Frame, now_ms: int) -> Step[ReceiverState]:
        """Spec 9.3: a repeat the anti-replay window already saw. Record data is not
        delivered again; its record goes into the next RECORD_ACK, at once if the
        repeat polls. A repeated RECORD_CANCEL gets the record's current final
        status. Nothing else is touched, and no timer moves (decision 0076)."""
        h, body = frame.header, frame.body
        if (
            not isinstance(h, SessionHeader)
            or h.session_id != self.config.session_id
            or h.dir_responder is self.config.responder
        ):
            return Step(state)
        if isinstance(body, RecordCancel):
            return self._cancelled(state, h, body, now_ms)
        if not isinstance(body, RecordSingle | RecordFragment) or body.channel not in state.open:
            return Step(state)
        records = state.records(body.channel)
        if body.record_id not in records.partial and body.record_id not in records.finished:
            return Step(state)
        state = self._changed(state, body.channel, body.record_id)
        if h.poll:
            return self._acknowledge(state, state.changed, now_ms)
        return Step(state)

    def _record_frame(self, state: ReceiverState, frame: Frame, now_ms: int) -> Step[ReceiverState]:
        h, body = frame.header, frame.body
        assert isinstance(h, SessionHeader)
        if h.dir_responder is self.config.responder or not isinstance(
            body, RecordSingle | RecordFragment
        ):
            return Step(state)
        channel, record_id = body.channel, body.record_id
        if channel not in state.open:
            # Spec 7.1: records on a channel that is not open end REJECTED 0x03.
            state = self._finish(
                state, channel, record_id, Final(Status.REJECTED, REJECT_CHANNEL_CLOSED), 0
            )
            return Step(state)
        verdict = self._window(state.records(channel), record_id)
        if verdict == "violation":
            return Step(state, (RaiseError(h, ErrorCode.INVALID_RECORD),))
        if verdict == "stale":
            return Step(state)
        if verdict == "finished":
            return Step(
                self._changed(state, channel, record_id)
            )  # report it again, never redeliver
        if verdict == "new":
            if self._beyond_credit(state):
                # Spec 7.7: a new record beyond the advertised credit is dropped and
                # not acknowledged; fragments of admitted records always pass (F02).
                return Step(state)
            if (
                isinstance(body, RecordFragment)
                and state.incomplete() >= self.config.max_incomplete
            ):
                # No incomplete-record slot: the new record is dropped unseen, not
                # rejected, and its sender's retransmission is taken once a slot
                # frees (decision 0040).
                return Step(state)
            state = self._admit(state, channel, record_id)
        if isinstance(body, RecordSingle):
            return self._single(state, body, h.packed, now_ms)
        return self._fragment(state, body, h.packed, now_ms)

    @staticmethod
    def _window(records: ChannelRecords, record_id: int) -> str:
        """Spec 7.2 rules 1 to 5, with never-seen IDs behind the newest new (0037)."""
        if record_id in records.partial:
            return "continue"
        if record_id in records.finished:
            return "finished"
        if records.newest is None:
            return "new"
        ahead = (record_id - records.newest) % 0x10000
        if 1 <= ahead <= WINDOW:
            return "new"
        if WINDOW < ahead < 0x8000:
            return "violation"
        behind = (records.newest - record_id) % 0x10000
        if behind < WINDOW and record_id not in records.seen:
            return "new"  # arrived after a newer record: never seen, still in the window
        return "stale"

    @staticmethod
    def _admit(state: ReceiverState, channel: int, record_id: int) -> ReceiverState:
        records = state.records(channel)
        newest = records.newest
        if newest is None or 1 <= (record_id - newest) % 0x10000 <= WINDOW:
            newest = record_id
        seen = {r for r in records.seen | {record_id} if (newest - r) % 0x10000 < WINDOW}
        return RecordReceiver._put(
            state, channel, replace(records, newest=newest, seen=frozenset(seen))
        )

    def _single(
        self, state: ReceiverState, body: RecordSingle, is_packed: bool, now_ms: int
    ) -> Step[ReceiverState]:
        step = self._whole(state, body.channel, body.record_id, body.record, is_packed, 0, now_ms)
        if step.actions:  # taken, and not rejected
            step = Step(replace(step.state, used=step.state.used + 1), step.actions)
        return step

    def _whole(
        self,
        state: ReceiverState,
        channel: int,
        record_id: int,
        data: bytes,
        is_packed: bool,
        held: int,
        now_ms: int,
    ) -> Step[ReceiverState]:
        """Every byte of a record is here, ``held`` of them counted already. A packed one is
        unpacked, and the limits hold for the record itself (spec 7.2)."""
        cfg, why = self.config, None
        if is_packed:
            try:
                data = unpacked(data, cfg.max_record)
            except TooLong:
                why = REJECT_TOO_LARGE
            except Unreadable:
                why = REJECT_INCONSISTENT
        elif len(data) > cfg.max_record:
            why = REJECT_TOO_LARGE
        if why is None and state.held_bytes - held + len(data) > cfg.reassembly_bytes:
            why = REJECT_RESOURCES
        if why is not None:
            final = Final(Status.REJECTED, why)
            return Step(self._finish(state, channel, record_id, final, held))
        final = Final(Status.RECEIVED, size=len(data))
        state = self._finish(state, channel, record_id, final, held - len(data))
        wait = StartTimer(_app_timer(channel, record_id), now_ms + cfg.application_timeout_ms)
        return Step(state, (RecordComplete(channel, record_id, data), wait))

    def _fragment(
        self, state: ReceiverState, body: RecordFragment, is_packed: bool, now_ms: int
    ) -> Step[ReceiverState]:
        cfg = self.config
        channel, record_id = body.channel, body.record_id
        records = state.records(channel)
        partial = records.partial.get(record_id)
        timer = _timer(channel, record_id)

        def reject(reason: int, freed: int) -> Step[ReceiverState]:
            final = Final(Status.REJECTED, reason)
            return Step(
                self._finish(state, channel, record_id, final, freed), (CancelTimer(timer),)
            )

        if partial is None:
            if body.count > cfg.max_record:  # spec 7.2: before any allocation
                return reject(REJECT_TOO_LARGE, 0)
            partial = Partial(body.count, MappingProxyType({}), 0, now_ms, is_packed)
        held = partial.size
        if body.count != partial.count or is_packed is not partial.packed:
            return reject(REJECT_INCONSISTENT, held)
        existing = partial.parts.get(body.index)
        if existing is not None:
            if existing != body.fragment:
                return reject(REJECT_INCONSISTENT, held)
            return Step(self._changed(state, channel, record_id))  # a duplicate fragment
        size = partial.size + len(body.fragment)
        if size > cfg.max_record:  # spec 7.2: as soon as the running total exceeds it
            return reject(REJECT_TOO_LARGE, held)
        if state.held_bytes + len(body.fragment) > cfg.reassembly_bytes:
            return reject(REJECT_RESOURCES, held)
        parts = MappingProxyType({**partial.parts, body.index: body.fragment})
        partial = Partial(partial.count, parts, size, now_ms, is_packed)
        state = replace(
            state, held_bytes=state.held_bytes + len(body.fragment), used=state.used + 1
        )
        if len(parts) < partial.count:
            records = state.records(channel)
            records = replace(
                records, partial=MappingProxyType({**records.partial, record_id: partial})
            )
            state = self._changed(self._put(state, channel, records), channel, record_id)
            return Step(state, (StartTimer(timer, now_ms + cfg.expiry_ms),))
        data = b"".join(parts[i] for i in range(partial.count))
        step = self._whole(state, channel, record_id, data, is_packed, size, now_ms)
        return Step(step.state, (CancelTimer(timer), *step.actions))

    # ------------------------------------------------------ acknowledgement

    def credit(self, state: ReceiverState) -> int:
        """New fragments this station takes now (spec 7.7, decision 0040).

        The free reassembly bytes counted in full-size fragments. When every
        incomplete-record slot is taken, no more than the fragments still missing
        from the incomplete records: enough for admitted records to finish, none
        for a new one. The sender spends credit oldest record first, so those
        fragments come before any new record."""
        free = max(0, self.config.reassembly_bytes - state.held_bytes)
        by_bytes = free // (self.config.mtu - FRAGMENT_OVERHEAD)
        if state.incomplete() >= self.config.max_incomplete:
            missing = sum(
                p.count - len(p.parts) for c in state.channels.values() for p in c.partial.values()
            )
            by_bytes = min(by_bytes, missing)
        return min(0xFFFF, by_bytes)

    def _beyond_credit(self, state: ReceiverState) -> bool:
        advertised = self.config.initial_credit if state.advertised is None else state.advertised
        return state.used >= advertised

    def entry(self, state: ReceiverState, channel: int, record_id: int) -> RecordAckEntry | None:
        """The record's current RECORD_ACK entry (spec 7.4), or None if unknown.

        A PARTIAL entry reports every fragment held, as far as 256 reach. It ends at the
        last one held and starts at 0, or later when that is more than 256 before the
        end, but never after the first gap: what lies before its base is not reported,
        and the sender sends it again if an earlier RECORD_ACK was lost (decision 0118)."""
        records = state.records(channel)
        final = records.finished.get(record_id)
        if final is not None:
            if final.status is Status.RECEIVED:
                return AckReceived(channel, record_id)
            if final.status is Status.ACCEPTED:
                return AckAccepted(channel, record_id)
            return AckRejected(channel, record_id, final.reason or 0)
        partial = records.partial.get(record_id)
        if partial is None:
            return None
        missing = next(i for i in range(partial.count) if i not in partial.parts)
        end = max(partial.parts, default=0) // 8 + 1  # in bytes of the whole bitmap
        base = 8 * min(missing // 8, max(0, end - BITMAP_BYTES))
        bitmap = bytearray(min(end - base // 8, BITMAP_BYTES))
        for index in partial.parts:
            if base <= index < base + 8 * len(bitmap):
                bitmap[(index - base) // 8] |= 1 << ((index - base) % 8)
        return AckPartial(channel, record_id, base, bytes(bitmap))

    @staticmethod
    def _entry_size(entry: RecordAckEntry) -> int:
        if isinstance(entry, AckPartial):
            return 7 + len(entry.bitmap)
        return 5 if isinstance(entry, AckRejected) else 4

    def _acknowledge(
        self, state: ReceiverState, keys: tuple[tuple[int, int], ...], now_ms: int
    ) -> Step[ReceiverState]:
        """RECORD_ACK frames for ``keys``, newest change first, at most 16 entries
        and the MTU per frame (spec 7.4). Nothing to report sends nothing."""
        entries = [e for k in keys if (e := self.entry(state, *k)) is not None]
        if not entries:
            return Step(state)
        frames: list[Frame] = []
        batch: list[RecordAckEntry] = []
        size = SESSION_OVERHEAD + 3
        for entry in entries:
            cost = self._entry_size(entry)
            if batch and (len(batch) == ACK_ENTRIES or size + cost > self.config.mtu):
                frames.append(self._ack_frame(state, batch))
                batch, size = [], SESSION_OVERHEAD + 3
            batch.append(entry)
            size += cost
        frames.append(self._ack_frame(state, batch))
        return Step(state, (Acknowledge(tuple(frames)),))

    def _ack_frame(self, state: ReceiverState, entries: list[RecordAckEntry]) -> Frame:
        cfg = self.config
        header = SessionHeader(FrameType.RECORD_ACK, cfg.session_id, 0, cfg.responder, False)
        return Frame(header, RecordAck(self.credit(state), tuple(entries)))

    def _ack_sent(self, state: ReceiverState, frame: Frame) -> Step[ReceiverState]:
        """An own RECORD_ACK or LINK_PROBE_REPLY is on the air: its credit is now the
        advertised one (decision 0040), and the ACK's entries, as they still are,
        leave the change list (decision 0038)."""
        body = frame.body
        if isinstance(body, LinkProbeReply):
            return Step(replace(state, advertised=body.credit, used=0))
        if not isinstance(body, RecordAck):
            return Step(state)
        state = replace(state, advertised=body.credit, used=0)
        reported = {
            (e.channel, e.record_id)
            for e in body.entries
            if self.entry(state, e.channel, e.record_id) == e
        }
        return Step(replace(state, changed=tuple(k for k in state.changed if k not in reported)))

    def _probed(self, state: ReceiverState, now_ms: int) -> Step[ReceiverState]:
        """A LINK_PROBE while records are outstanding is answered with a RECORD_ACK
        (spec 7.4): every unreported change, every incomplete record, every record
        still with the application, and recent final statuses, which a sender
        waiting after RECEIVED polls for (spec 7.6, decision 0038)."""
        recent = {k: t for k, t in state.finals.items() if now_ms - t < RECENT_FINAL_MS}
        state = replace(state, finals=MappingProxyType(recent))
        keys = list(state.changed)
        for channel, records in sorted(state.channels.items()):
            keys += [(channel, r) for r in sorted(records.partial)]
            keys += [
                (channel, r) for r, f in records.finished.items() if f.status is Status.RECEIVED
            ]
        keys += sorted(recent, key=lambda k: -recent[k])
        unique = tuple(dict.fromkeys(keys))
        return self._acknowledge(state, unique, now_ms)

    def _answer(self, state: ReceiverState, event: AppAnswer, now_ms: int) -> Step[ReceiverState]:
        """Spec 7.5: the application's answer ends RECEIVED, releases the bytes and
        is reported at once."""
        channel, record_id = event.channel, event.record_id
        current = state.records(channel).finished.get(record_id)
        if current is None or current.status is not Status.RECEIVED:
            return Step(state)
        final = (
            Final(Status.ACCEPTED)
            if event.accepted
            else Final(Status.REJECTED, event.reason if event.reason is not None else 0x10)
        )
        state = self._put(state, channel, _settled(state.records(channel), {record_id: final}))
        finals = MappingProxyType({**state.finals, (channel, record_id): now_ms})
        state = replace(state, held_bytes=state.held_bytes - current.size, finals=finals)
        state = self._changed(state, channel, record_id)
        ack = self._acknowledge(state, state.changed, now_ms)
        return Step(ack.state, (CancelTimer(_app_timer(channel, record_id)), *ack.actions))

    def _cancelled(
        self, state: ReceiverState, h: SessionHeader, body: RecordCancel, now_ms: int
    ) -> Step[ReceiverState]:
        """Spec 7.6: RECORD_CANCEL discards partial state and is answered REJECTED
        0x05, or ACCEPTED if the application already accepted the record."""
        channel, record_id = body.channel, body.record_id
        if channel not in state.open:
            return Step(state)
        records = state.records(channel)
        verdict = self._window(records, record_id)
        if verdict == "violation":
            return Step(state, (RaiseError(h, ErrorCode.INVALID_RECORD),))
        if verdict == "stale":
            return Step(state)
        actions: list[Action] = []
        cancelled = Final(Status.REJECTED, REJECT_CANCELLED)
        if verdict == "new":  # never seen: remembered as cancelled, so late fragments are too
            state = self._finish(
                self._admit(state, channel, record_id), channel, record_id, cancelled, 0
            )
        elif verdict == "continue":
            partial = records.partial[record_id]
            state = self._finish(state, channel, record_id, cancelled, partial.size)
            actions.append(CancelTimer(_timer(channel, record_id)))
        else:
            final = records.finished[record_id]
            if final.status is Status.RECEIVED:  # with the application, not yet answered
                state = self._put(
                    state, channel, _settled(state.records(channel), {record_id: cancelled})
                )
                state = replace(state, held_bytes=state.held_bytes - final.size)
                actions += [
                    CancelTimer(_app_timer(channel, record_id)),
                    RecordWithdrawn(channel, record_id),
                ]
            state = self._changed(state, channel, record_id)
        ack = self._acknowledge(state, state.changed, now_ms)
        return Step(ack.state, (*actions, *ack.actions))

    # ------------------------------------------------------------- endings

    def _expired(self, state: ReceiverState, name: str, now_ms: int) -> Step[ReceiverState]:
        _, channel_text, record_text = name.split(":")
        channel, record_id = int(channel_text), int(record_text)
        partial = state.records(channel).partial.get(record_id)
        if partial is None:
            return Step(state)
        if now_ms - partial.touched_ms < self.config.expiry_ms:
            return Step(state)  # pragma: no cover - every progress restarts the timer
        # Spec 7.3: the receiver stopped holding fragments that made no progress;
        # that is its resources, not the sender's deadline, so 0x84, retryable.
        final = Final(Status.REJECTED, REJECT_RESOURCES)
        return Step(self._finish(state, channel, record_id, final, partial.size))

    def _channel_gone(self, state: ReceiverState, number: int) -> Step[ReceiverState]:
        """Spec 7.1 (revision 12): a closing channel ends every record not yet
        decided as REJECTED 0x03: incomplete ones, and complete ones still waiting
        for the application, whose bytes are released and whose application is told
        they are withdrawn; its late answer then finds nothing. A record the
        application already accepted stays ACCEPTED: a close never undoes an
        acceptance (H02; decision 0072). Then the channel's history is dropped
        (decision 0074)."""
        records = state.records(number)
        closed = Final(Status.REJECTED, REJECT_CHANNEL_CLOSED)
        actions: list[Action] = []
        for record_id, partial in sorted(records.partial.items()):
            state = self._finish(state, number, record_id, closed, partial.size)
            actions.append(CancelTimer(_timer(number, record_id)))
        records = state.records(number)
        waiting = sorted(r for r, f in records.finished.items() if f.status is Status.RECEIVED)
        if waiting:
            freed = sum(records.finished[r].size for r in waiting)
            state = self._put(state, number, _settled(records, dict.fromkeys(waiting, closed)))
            state = replace(state, held_bytes=state.held_bytes - freed)
            for record_id in waiting:
                actions += [
                    CancelTimer(_app_timer(number, record_id)),
                    RecordWithdrawn(number, record_id),
                ]
        # The channel's lifetime is over: a new channel on the number starts with
        # fresh record IDs from 0 (spec 7.2) and no history of the old one (0074).
        channels = MappingProxyType({k: v for k, v in state.channels.items() if k != number})
        finals = MappingProxyType({k: v for k, v in state.finals.items() if k[0] != number})
        changed = tuple(c for c in state.changed if c[0] != number)
        state = replace(
            state, channels=channels, finals=finals, changed=changed, open=state.open - {number}
        )
        return Step(state, tuple(actions))
