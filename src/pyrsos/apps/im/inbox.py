# SPDX-License-Identifier: AGPL-3.0-or-later
"""Receiving Pyrsos-IM records into a durable inbox (spec 10.3, 7.5; T5.2).

For each complete record on a Pyrsos-IM channel:

1. validate it (spec 10.3 step 1), rejecting with the IM reason;
2. if (peer, UID) is in the duplicate store, accept without showing it again;
3. otherwise commit the message and its duplicate entry in one atomic step,
   then accept.

Only steps 2 and 3 lead to ACCEPTED. If the commit fails, the record is
rejected with 0x93, retryable (spec 10.3, M04): acceptance is never given on
the strength of anything volatile.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from pyrsos.apps.im.codec import MAX_TEXT_DEFAULT, ImRecordError, ImReject, Message, decode_record
from pyrsos.recent import RECEIVED, Recent
from pyrsos.transport.runtime import Answer, ReceivedRecord


class InboxUnavailable(Exception):
    """The inbox could not commit; nothing of the message was stored."""


class InboxStore(Protocol):
    def commit_if_new(self, peer: str, message: Message, arrived_utc_s: int | None) -> bool:
        """Stores the message and its (peer, UID) duplicate entry in one atomic
        transaction and returns True, or returns False and stores nothing if
        the entry already exists. Raises InboxUnavailable if it cannot commit."""


@dataclass(frozen=True, slots=True)
class Received:
    """What the inbox did with a record, for the gateway's events and logs."""

    peer: str
    message: Message | None
    outcome: str  # "stored", "duplicate" or "rejected"
    reason: int | None = None


class Inbox:
    """The Pyrsos-IM record handler of a gateway (Guide 6.6: on_record)."""

    def __init__(self, store: InboxStore, max_text: int = MAX_TEXT_DEFAULT) -> None:
        self.store = store
        self.max_text = max_text  # this station's own maximum (spec 10.1)
        self.log: list[Received] = Recent(RECEIVED)
        self.listeners: list[Callable[[Received], None]] = []  # hear every record handled

    def receive(self, peer: str, record: bytes, arrived_utc_s: int | None) -> Answer:
        try:
            message = decode_record(record, self.max_text)
        except ImRecordError as e:
            self._record(Received(peer, None, "rejected", e.reason))
            return Answer(False, e.reason)
        try:
            new = self.store.commit_if_new(peer, message, arrived_utc_s)
        except InboxUnavailable:
            self._record(Received(peer, message, "rejected", ImReject.STORAGE_FAILURE))
            return Answer(False, ImReject.STORAGE_FAILURE)  # 0x93: retryable
        self._record(Received(peer, message, "stored" if new else "duplicate"))
        return Answer(True)

    def _record(self, received: Received) -> None:
        self.log.append(received)
        for listener in self.listeners:
            listener(received)

    def on_record(self, record: ReceivedRecord, arrived_utc_s: int | None = None) -> Answer:
        """The runtime's RecordHandler for a Pyrsos-IM channel."""
        return self.receive(record.peer, record.data, arrived_utc_s)
