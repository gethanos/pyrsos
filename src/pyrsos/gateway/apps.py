# SPDX-License-Identifier: AGPL-3.0-or-later
"""The apps an operator added, and their records (decision 0168).

An app is off, or on: then the station accepts channels for it, and it may send. The gateway
keeps what arrives and answers ACCEPTED once it is stored, whether a browser has the app open or
not; the app says when it is finished with a record. What an app sends goes over one channel to
each station, opened with the first record. Nothing of an app runs here.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from typing import Any, NamedTuple

from pyrsos.codec import ProfileRef
from pyrsos.codec.constants import TLV_CRITICAL
from pyrsos.codec.registry import RecordRejectReason
from pyrsos.codec.tlv import Tlv
from pyrsos.gateway.appfile import AppFile
from pyrsos.gateway.logs import LOGGER
from pyrsos.gateway.store import SentRecord, Store, StoredApp, StoreFailed
from pyrsos.state import AppSupport, Phase
from pyrsos.transport.runtime import (
    Answer,
    ChannelChange,
    ReceivedRecord,
    RecordResult,
    Session,
    StationRuntime,
)

IDENTITY = 0x10  # the channel parameter that names the app (spec 5.7)
RECORD_MAX = 4_000  # bytes an app may send at once
WAITING_MAX = 8  # records of one app that are not over
SETTINGS_MAX = 32_768  # bytes

log = logging.getLogger(LOGGER)


class AppRefused(Exception):
    """What was asked for cannot be done; ``code`` says why."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class _Sent(NamedTuple):
    """A sent record that is not over, as the store and its app know it."""

    id: int
    app: int
    key: str


class _Waiting(NamedTuple):
    """A record for which no channel is open yet."""

    app: ProfileRef
    session: int
    data: bytes


def support(app: StoredApp) -> AppSupport:
    """What the station says and accepts for ``app``: a peer has to have the same one."""

    def same(params: tuple[Tlv, ...]) -> bool:
        return [t.value for t in params if t.base == IDENTITY] == [app.identity]

    own = Tlv(IDENTITY | TLV_CRITICAL, app.identity)
    return AppSupport(app.profile, (own,), frozenset({IDENTITY}), same)


class Apps:
    def __init__(self, runtime: StationRuntime, store: Store) -> None:
        self.runtime = runtime
        self.store = store
        self.listeners: list[Callable[[str, dict[str, Any]], object]] = []
        self._waiting: dict[_Sent, _Waiting] = {}  # in order
        self._under_way: dict[tuple[int, int, int], _Sent] = {}  # session, channel, record
        store.app_sent_recover()
        for app in store.apps():
            if app.on:
                self._serve(app)
        runtime.on_channel(self._channel)
        runtime.on_record_result(self._result)
        runtime.on_session_event(lambda key, kind: self._soon())

    # -------------------------------------------------------------- the operator

    def all(self) -> list[StoredApp]:
        return self.store.apps()

    def get(self, app: int) -> StoredApp:
        found = next((a for a in self.all() if a.id == app), None)
        if found is None:
            raise AppRefused("no_such_app")
        return found

    def add(self, file: AppFile, update: bool = False) -> StoredApp:
        """A new app, which is off; or with ``update`` another release of one that is here. A file
        never replaces an app without it."""
        same = next((a for a in self.all() if a.identity == file.identity), None)
        if same is None:
            if any(a.profile.profile_id == file.profile.profile_id for a in self.all()):
                raise AppRefused("number_in_use")
            return self.get(self.store.app_add(file))
        if same.profile.profile_id != file.profile.profile_id:
            raise AppRefused("another_number")
        if not update:
            raise AppRefused("is_an_update")
        other_format = same.profile != file.profile
        if other_format and same.records:
            raise AppRefused("records_waiting")  # the new release might not understand them
        self.store.app_update(same.id, file)
        updated = self.get(same.id)
        if other_format and same.on:
            self._stop(same, "app_updated")
            self._serve(updated)
        self._tell("changed", {"app": same.id})
        return updated

    def turn(self, app: int, on: bool) -> StoredApp:
        found = self.get(app)
        if found.on != on:
            self.store.app_turn(app, on)
            if on:
                self._serve(found)
            else:
                self._stop(found, "app_off")
            self._tell("changed", {"app": app})
        return self.get(app)

    def remove(self, app: int, with_records: bool = False) -> None:
        """The app and all its data. ``with_records``: also with records that it is not
        finished with."""
        found = self.get(app)
        if found.records and not with_records:
            raise AppRefused("records_waiting")
        self.store.app_remove(app)
        if found.on:
            self._stop(found, "app_off")
        self._tell("changed", {"app": app})

    def _serve(self, app: StoredApp) -> None:
        def take(record: ReceivedRecord) -> Answer:
            return self._take(app.id, record)

        self.runtime.serve(support(app), take)

    def _stop(self, app: StoredApp, why: str) -> None:
        for sent, waiting in list(self._waiting.items()):
            if waiting.app == app.profile:
                self._over(sent, "not_sent", why)
        self.runtime.withdraw(app.profile)

    # ------------------------------------------------------------------ received

    def _take(self, app: int, record: ReceivedRecord) -> Answer:
        try:
            kept = self.store.app_keep(app, record.peer, record.data, self.runtime.clock.utc_s())
        except StoreFailed as e:
            log.error("a record for an app is not kept: %s", e)
            kept = None
        if kept is None:
            return Answer(False, RecordRejectReason.RESOURCES_EXHAUSTED)
        self._tell("record", {"app": app, "id": kept, "from": record.peer})
        return Answer(True)

    # ---------------------------------------------------------------------- sent

    def send(self, app: int, key: str, peer: str, data: bytes) -> tuple[SentRecord, bool]:
        """Sends a record of ``app`` to ``peer``, with which a session is open, and says whether
        ``key`` is new. A key that was used before sends nothing and gives its record."""
        found = self.get(app)
        digest = hashlib.sha256(data).digest()
        before = self.store.app_sent_by_key(app, key)
        if before is None:
            if not found.on:
                raise AppRefused("app_off")
            if not 1 <= len(data) <= RECORD_MAX:
                raise AppRefused("record_size")
            session = self._session_with(peer)
            if session is None:
                raise AppRefused("no_session")
            if sum(s.state in ("queued", "sending") for s in self.store.app_sent(app)) >= (
                WAITING_MAX
            ):
                raise AppRefused("too_many_waiting")
            before, new = self.store.app_send_once(app, key, peer, digest)
            if new:
                waiting = _Waiting(found.profile, session.key, data)
                self._waiting[_Sent(before.id, app, key)] = waiting
                self._pump()
                return self.store.app_sent_by_key(app, key) or before, True
        if (before.peer, before.digest) != (peer, digest):
            raise AppRefused("key_used")
        return before, False

    def _session_with(self, peer: str) -> Session | None:
        return next(
            (
                s
                for s in self.runtime.sessions.values()
                if s.peer == peer and s.up and s.state.phase is not Phase.CLOSED
            ),
            None,
        )

    def _pump(self) -> None:
        """Hands over what waits, in order, where its channel is open, and asks for a channel
        where there is none. Not from inside the runtime's event handling (decision 0063)."""
        held: set[tuple[ProfileRef, int]] = set()
        for sent, waiting in list(self._waiting.items()):
            where = waiting.app, waiting.session
            session = self.runtime.sessions.get(waiting.session)
            if session is None or session.state.phase is Phase.CLOSED:
                self._over(sent, "not_sent", "session_ended")
                continue
            if where in held:
                continue
            held.add(where)  # unless it goes, what follows waits for it
            if session.state.phase is not Phase.CONNECTED or session.quiescing is not None:
                continue  # recovering or moving: it goes on afterwards
            link = next(
                (
                    c
                    for c in self.runtime.channels_to(session.peer, waiting.app)
                    if c.session == waiting.session
                ),
                None,
            )
            if link is None:
                if self.runtime.open_channel(waiting.session, waiting.app) is None:
                    self._over(sent, "not_sent", "no_channel_free")
                    held.discard(where)
                continue
            self._move(sent, "sending", None)  # before it can be on the air
            record = self.runtime.send_record(link.session, link.channel, waiting.data)
            if record is None:  # larger than the peer takes
                self._over(sent, "not_sent", "record_size")
            else:
                self._under_way[(link.session, link.channel, record)] = sent
                del self._waiting[sent]
            held.discard(where)

    def _soon(self) -> None:
        if self._waiting:
            scheduler = self.runtime.scheduler
            scheduler.schedule(scheduler.now_ms, self._pump)

    def _channel(self, change: ChannelChange) -> None:
        if change.state == "refused":
            why = "no_answer" if change.status is None else f"status_{change.status}"
            for sent, waiting in list(self._waiting.items()):
                if (waiting.app, waiting.session) == (change.app, change.session):
                    self._over(sent, "not_sent", why)
        self._soon()

    def _result(self, result: RecordResult) -> None:
        sent = self._under_way.pop((result.session, result.channel, result.record_id), None)
        if sent is not None:
            reason = None if result.reason is None else f"{result.reason:#04x}"
            self._over(sent, result.outcome, reason)

    def _over(self, sent: _Sent, state: str, reason: str | None) -> None:
        self._waiting.pop(sent, None)
        self._move(sent, state, reason)
        self._tell("result", {"app": sent.app, "key": sent.key, "state": state, "reason": reason})

    def _move(self, sent: _Sent, state: str, reason: str | None) -> None:
        try:
            self.store.app_sent_move(sent.id, state, reason)
        except StoreFailed as e:  # it is told all the same, and a restart settles the store
            log.error("what became of an app's record is not kept: %s", e)

    def _tell(self, kind: str, data: dict[str, Any]) -> None:
        for listener in self.listeners:
            listener(kind, data)
