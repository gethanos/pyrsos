# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sending Pyrsos-IM messages: states, retry across sessions by UID, and expiry
(spec 10.4; T5.3).

A message is stored with its UID before anything is sent, and keeps that UID
for life: every retry, in any session, carries it, so the receiver's duplicate
store shows it once (10.3, M03). Its state follows spec 10.4:

- Queued: submitted and stored with its UID;
- Sending: handed to the transport, which is not delivery;
- Delivered: the transport reported ACCEPTED, the only proof of delivery;
- Failed: REJECTED without bit 7 (except 0x03), too long for the peer, or expired;
- Pending retry: REJECTED with bit 7 or 0x03 (channel closed), or the outcome is unknown.

Every change is one conditional update in the store, applied only while the
message is in a state it may leave, so the stored result does not depend on
which of two events is handled first (decision 0051): Delivered is final; a
message Failed by expiry still becomes Delivered if ACCEPTED arrives, because
that is what happened; nothing else leaves Failed.
"""

from __future__ import annotations

import enum
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from pyrsos.apps.im.codec import Message, encode_message, new_uid, peer_max_text
from pyrsos.transport.runtime import ChannelLink, RecordResult

EXPIRY_MS = 24 * 3600 * 1000  # spec 10.4 simulation default
RETRY_FIRST_MS = 30_000  # wait after a retryable outcome, doubling
RETRY_MAX_MS = 600_000
EXPIRED = "expired"
CHANNEL_CLOSED = 0x03  # spec 7.4: REJECTED because the channel closed
PEER_LIMIT = "too long for the peer"


class State(enum.Enum):
    QUEUED = "queued"
    SENDING = "sending"
    DELIVERED = "delivered"
    FAILED = "failed"
    PENDING_RETRY = "pending_retry"


OPEN = (State.QUEUED, State.SENDING, State.PENDING_RETRY)


@dataclass(frozen=True, slots=True)
class OutboxEntry:
    id: int
    peer: str
    message: Message
    state: State
    reason: (
        str | None
    )  # why it failed: a reject reason as "0x12", "expired" or "too long for the peer"
    expires_utc_s: int | None  # when it expires, if the station knew the time


class OutboxStore(Protocol):
    def outbox_add(self, peer: str, message: Message, expires_utc_s: int | None) -> int:
        """Stores a new Queued message durably; returns its id."""

    def outbox_entry(self, entry_id: int) -> OutboxEntry: ...

    def outbox_open(self) -> list[OutboxEntry]:
        """Queued, Sending and Pending-retry messages, oldest first."""

    def outbox_move(
        self,
        entry_id: int,
        to: State,
        allowed: tuple[State, ...],
        reason: str | None = None,
        also_failed_by: str | None = None,
    ) -> bool:
        """Moves the message to ``to`` if it is in one of ``allowed`` (or Failed
        with the reason ``also_failed_by``); returns whether it moved."""

    def outbox_add_once(
        self, client: int, key: str, peer: str, message: Message, expires_utc_s: int | None
    ) -> tuple[int, bool]:
        """As outbox_add, together with the client's idempotency key, atomically;
        a key used before returns its message and stores nothing (spec 13.2)."""

    def outbox_recover(self) -> int:
        """After a restart: Queued, Sending and Pending retry become Pending retry."""


class Link(Protocol):
    """What the outbox needs from the gateway's transport."""

    def channel_to(self, peer: str) -> ChannelLink | None:
        """An open Pyrsos-IM channel to ``peer``, if any."""

    def send(self, link: ChannelLink, record: bytes, expires_in_ms: int) -> int | None:
        """Hands the record to the transport; returns its record ID, or None."""


class Outbox:
    def __init__(
        self,
        store: OutboxStore,
        link: Link,
        monotonic_ms: Callable[[], int],
        utc_s: Callable[[], int | None],
        randbits: Callable[[int], int] | None = None,
        expiry_ms: int = EXPIRY_MS,
    ) -> None:
        self.store = store
        self.link = link
        self._mono = monotonic_ms
        self._utc = utc_s
        self._randbits = randbits
        self.expiry_ms = expiry_ms
        self._deadline: dict[int, int] = {}  # id -> expiry on the monotonic clock
        self._next_try: dict[int, int] = {}  # id -> earliest retry
        self._backoff: dict[int, int] = {}
        self._in_flight: dict[tuple[int, int, int], int] = {}  # (session, channel, record) -> id
        self.listeners: list[Callable[[OutboxEntry], None]] = []  # hear every change of state

    # ------------------------------------------------------------ lifecycle

    def recover(self) -> int:
        """After a restart: unfinished messages become Pending retry and keep
        their UIDs. A stored expiry with a known time keeps what is left of it;
        without a time, the message gets a full expiry from now."""
        moved = self.store.outbox_recover()
        now, utc = self._mono(), self._utc()
        for entry in self.store.outbox_open():
            if entry.expires_utc_s is not None and utc is not None:
                self._deadline[entry.id] = now + (entry.expires_utc_s - utc) * 1000
            else:
                self._deadline[entry.id] = now + self.expiry_ms
        return moved

    def submit(self, peer: str, text: str, created_utc_s: int | None = None) -> int:
        """Stores a new message (spec 10.4 Queued) and returns its UID. The UID
        is stored before anything is sent and never changes."""
        utc = self._utc()
        created = created_utc_s if created_utc_s is not None else (utc or 0)
        uid = new_uid(self._randbits) if self._randbits is not None else new_uid()
        message = Message(uid, created, text)
        encode_message(message)  # refuses empty or over-long text before storing
        expires = None if utc is None else utc + self.expiry_ms // 1000
        entry_id = self.store.outbox_add(peer, message, expires)
        self._deadline[entry_id] = self._mono() + self.expiry_ms
        self._announce(entry_id)
        self.pump()
        return uid

    def submit_once(self, client: int, key: str, peer: str, text: str) -> tuple[OutboxEntry, bool]:
        """As submit, for an API client's idempotency key: the key is stored with
        the message before anything is queued, and a repeated key returns the
        existing message without queueing a second one (spec 13.2, G01)."""
        utc = self._utc()
        uid = new_uid(self._randbits) if self._randbits is not None else new_uid()
        message = Message(uid, utc or 0, text)
        encode_message(message)
        expires = None if utc is None else utc + self.expiry_ms // 1000
        entry_id, new = self.store.outbox_add_once(client, key, peer, message, expires)
        if new:
            self._deadline[entry_id] = self._mono() + self.expiry_ms
            self._announce(entry_id)
            self.pump()
        return self.store.outbox_entry(entry_id), new

    # ----------------------------------------------------------------- sending

    def pump(self) -> None:
        """Sends what is due: Queued and Pending-retry messages whose peer has an
        open Pyrsos-IM channel; fails what has expired."""
        now = self._mono()
        busy = set(self._in_flight.values())
        for entry in self.store.outbox_open():
            if entry.id in busy:
                continue
            if now >= self._deadline.get(entry.id, now + 1):
                self._fail(entry.id, EXPIRED)
                continue
            if entry.state is State.SENDING or now < self._next_try.get(entry.id, 0):
                continue
            link = self.link.channel_to(entry.peer)
            if link is None:
                continue
            record = encode_message(entry.message)
            if len(entry.message.text.encode("utf-8")) > peer_max_text(link.peer_params):
                self._fail(entry.id, PEER_LIMIT)  # spec 10.1: never longer than the peer's maximum
                continue
            left = self._deadline[entry.id] - now
            record_id = self.link.send(link, record, left)  # the transport cancels it at expiry
            if record_id is None:
                continue
            self._move(entry.id, State.SENDING, (State.QUEUED, State.PENDING_RETRY))
            self._in_flight[(link.session, link.channel, record_id)] = entry.id

    def result(self, result: RecordResult) -> None:
        """The transport's final outcome for a record this outbox sent."""
        entry_id = self._in_flight.pop((result.session, result.channel, result.record_id), None)
        if entry_id is None:
            return
        if result.outcome == "accepted":
            self._move(entry_id, State.DELIVERED, OPEN, also_failed_by=EXPIRED)
            return
        expired = self._mono() >= self._deadline.get(entry_id, 0)
        if result.outcome == "rejected" and result.reason is not None:
            if result.reason == 0x05 or expired:
                self._fail(entry_id, EXPIRED)  # the transport cancelled it at expiry
            elif result.reason & 0x80 or result.reason == CHANNEL_CLOSED:
                # Retryable (spec 7.4), or cut off by its channel closing: the
                # receiver never decided about the message, and its UID makes a
                # resend safe (spec 10.4, revision 11; decision 0064).
                self._retry_later(entry_id)
            else:
                self._fail(entry_id, f"{result.reason:#04x}")
            return
        if expired:  # delivery unknown or not sent, and no time left
            self._fail(entry_id, EXPIRED)
        else:
            self._retry_later(entry_id)

    def _move(
        self,
        entry_id: int,
        to: State,
        allowed: tuple[State, ...],
        reason: str | None = None,
        also_failed_by: str | None = None,
    ) -> bool:
        """A state change in the store; listeners hear it only if it happened."""
        moved = self.store.outbox_move(entry_id, to, allowed, reason, also_failed_by)
        if moved:
            self._announce(entry_id)
        return moved

    def _announce(self, entry_id: int) -> None:
        if self.listeners:
            entry = self.store.outbox_entry(entry_id)
            for listener in self.listeners:
                listener(entry)

    def _fail(self, entry_id: int, reason: str) -> None:
        self._move(entry_id, State.FAILED, OPEN, reason=reason)

    def _retry_later(self, entry_id: int) -> None:
        self._move(entry_id, State.PENDING_RETRY, (State.QUEUED, State.SENDING))
        wait = min(RETRY_MAX_MS, self._backoff.get(entry_id, RETRY_FIRST_MS // 2) * 2)
        self._backoff[entry_id] = wait
        self._next_try[entry_id] = self._mono() + wait

    def session_ended(self, session: int) -> None:
        """Records of a session that ended without an outcome are not lost: the
        transport reports them "delivery unknown" and they are retried."""
        for key in [k for k in self._in_flight if k[0] == session]:
            self.result(RecordResult(key[0], key[1], key[2], "delivery_unknown"))
