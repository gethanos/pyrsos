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
from pyrsos.codec.frames import RecordFragment, RecordSingle
from pyrsos.codec.registry import ErrorCode
from pyrsos.state.channels import SessionEnding
from pyrsos.state.interface import Action, CancelTimer, Event, StartTimer, Step, TimerFired
from pyrsos.state.records import ChannelGone
from pyrsos.state.session import FrameReceived

WINDOW = 256  # record IDs (spec 7.2)
COMPLETED_CACHE = 256  # finished record IDs remembered per channel (spec 7.3)
MAX_INCOMPLETE = 8  # spec 7.3 simulation default, per session
REASSEMBLY_BYTES = 256 * 1024  # spec 7.3 simulation default, per session
INCOMPLETE_EXPIRY_MS = 300_000  # spec 7.3: without progress

REJECT_TOO_LARGE = 0x01
REJECT_INCONSISTENT = 0x02
REJECT_CHANNEL_CLOSED = 0x03
REJECT_RESOURCES = 0x84  # retryable


class Status(enum.Enum):
    RECEIVED = 1  # complete, with the application
    ACCEPTED = 2
    REJECTED = 3


@dataclass(frozen=True, slots=True)
class Final:
    status: Status
    reason: int | None = None


@dataclass(frozen=True, slots=True)
class Partial:
    count: int
    parts: Mapping[int, bytes]
    size: int  # fragment bytes held
    touched_ms: int  # last progress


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
    max_incomplete: int = MAX_INCOMPLETE
    reassembly_bytes: int = REASSEMBLY_BYTES
    expiry_ms: int = INCOMPLETE_EXPIRY_MS


@dataclass(frozen=True, slots=True)
class ReceiverState:
    channels: Mapping[int, ChannelRecords] = field(default_factory=lambda: MappingProxyType({}))
    open: frozenset[int] = frozenset()
    held_bytes: int = 0  # incomplete fragments plus complete records the application holds
    changed: tuple[
        tuple[int, int], ...
    ] = ()  # record status changes since the last ACK, newest first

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


# ------------------------------------------------------------------ actions


@dataclass(frozen=True, slots=True)
class RecordComplete(Action):
    """A whole record for the channel's application, handed over once (spec 7.5)."""

    channel: int
    record_id: int
    data: bytes


@dataclass(frozen=True, slots=True)
class RaiseError(Action):
    """A frame of this session needs an ERROR (spec 8.6), e.g. 0x0005."""

    header: SessionHeader
    code: int


# -------------------------------------------------------------- the machine


def _timer(channel: int, record_id: int) -> str:
    return f"reassembly:{channel}:{record_id}"


@dataclass(frozen=True, slots=True)
class RecordReceiver:
    config: ReceiverConfig

    def step(self, state: ReceiverState, event: Event, now_ms: int) -> Step[ReceiverState]:
        if isinstance(event, FrameReceived):
            return self._frame(state, event.frame, now_ms)
        if isinstance(event, ChannelUp):
            return Step(replace(state, open=state.open | {event.number}))
        if isinstance(event, ChannelGone):
            return self._channel_gone(state, event.number)
        if isinstance(event, TimerFired) and event.name.startswith("reassembly:"):
            return self._expired(state, event.name, now_ms)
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
        """Moves a record to the finished cache, keeping the newest 256."""
        records = state.records(channel)
        partial = {k: v for k, v in records.partial.items() if k != record_id}
        finished = {**records.finished, record_id: final}
        order = (*[r for r in records.order if r != record_id], record_id)
        while len(order) > COMPLETED_CACHE:
            finished.pop(order[0], None)
            order = order[1:]
        records = replace(
            records,
            partial=MappingProxyType(partial),
            finished=MappingProxyType(finished),
            order=order,
        )
        state = replace(self._put(state, channel, records), held_bytes=state.held_bytes - freed)
        return self._changed(state, channel, record_id)

    # --------------------------------------------------------------- frames

    def _frame(self, state: ReceiverState, frame: Frame, now_ms: int) -> Step[ReceiverState]:
        h, body = frame.header, frame.body
        if not isinstance(h, SessionHeader) or h.session_id != self.config.session_id:
            return Step(state)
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
            state = self._admit(state, channel, record_id)
        if isinstance(body, RecordSingle):
            return self._single(state, body)
        return self._fragment(state, body, now_ms)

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

    def _single(self, state: ReceiverState, body: RecordSingle) -> Step[ReceiverState]:
        channel, record_id, data = body.channel, body.record_id, body.record
        if len(data) > self.config.max_record:
            return Step(
                self._finish(state, channel, record_id, Final(Status.REJECTED, REJECT_TOO_LARGE), 0)
            )
        if state.held_bytes + len(data) > self.config.reassembly_bytes:
            return Step(
                self._finish(state, channel, record_id, Final(Status.REJECTED, REJECT_RESOURCES), 0)
            )
        state = replace(state, held_bytes=state.held_bytes + len(data))
        state = self._finish(state, channel, record_id, Final(Status.RECEIVED), 0)
        return Step(state, (RecordComplete(channel, record_id, data),))

    def _fragment(
        self, state: ReceiverState, body: RecordFragment, now_ms: int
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
            if state.incomplete() >= cfg.max_incomplete:
                return reject(REJECT_RESOURCES, 0)
            partial = Partial(body.count, MappingProxyType({}), 0, now_ms)
        held = partial.size
        if body.count != partial.count:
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
        partial = Partial(partial.count, parts, size, now_ms)
        state = replace(state, held_bytes=state.held_bytes + len(body.fragment))
        if len(parts) < partial.count:
            records = state.records(channel)
            records = replace(
                records, partial=MappingProxyType({**records.partial, record_id: partial})
            )
            state = self._changed(self._put(state, channel, records), channel, record_id)
            return Step(state, (StartTimer(timer, now_ms + cfg.expiry_ms),))
        data = b"".join(parts[i] for i in range(partial.count))
        state = self._finish(state, channel, record_id, Final(Status.RECEIVED), 0)
        return Step(state, (CancelTimer(timer), RecordComplete(channel, record_id, data)))

    # ------------------------------------------------------------- endings

    def _expired(self, state: ReceiverState, name: str, now_ms: int) -> Step[ReceiverState]:
        _, channel_text, record_text = name.split(":")
        channel, record_id = int(channel_text), int(record_text)
        partial = state.records(channel).partial.get(record_id)
        if partial is None:
            return Step(state)
        if now_ms - partial.touched_ms < self.config.expiry_ms:
            return Step(state)  # pragma: no cover - every progress restarts the timer
        final = Final(Status.REJECTED, REJECT_RESOURCES)  # retryable: send it again later
        return Step(self._finish(state, channel, record_id, final, partial.size))

    def _channel_gone(self, state: ReceiverState, number: int) -> Step[ReceiverState]:
        """Spec 7.1: records in flight on a closing channel end REJECTED 0x03 (H02)."""
        records = state.records(number)
        actions: list[Action] = []
        for record_id, partial in sorted(records.partial.items()):
            final = Final(Status.REJECTED, REJECT_CHANNEL_CLOSED)
            state = self._finish(state, number, record_id, final, partial.size)
            actions.append(CancelTimer(_timer(number, record_id)))
        return Step(replace(state, open=state.open - {number}), tuple(actions))
