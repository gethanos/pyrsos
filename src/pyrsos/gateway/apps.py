# SPDX-License-Identifier: AGPL-3.0-or-later
"""The apps of the station, and their records (decision 0168): those that come with the gateway
(decision 0172), and those that an operator added.

An app is off, or on: then the station accepts channels for it, and it may send. The gateway
keeps what arrives and answers ACCEPTED once it is stored, whether a browser has the app open or
not; the app says when it is finished with a record. What an app sends goes over one channel to
each station, opened with the first record. Each app has a limited time on the air
(``gateway/airtime.py``): a record that does not fit in what is left waits, and one that is
under way when the time is used up is withdrawn. For more at once, such as a file, the operator
approves a transfer, away from the calling frequencies (decision 0177). Nothing of an app runs
here.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, NamedTuple

from pyrsos.apps.im.calling import on_calling
from pyrsos.codec import ProfileRef
from pyrsos.codec.constants import TLV_CRITICAL
from pyrsos.codec.registry import RecordRejectReason
from pyrsos.codec.tlv import Tlv
from pyrsos.gateway.airtime import Airtime
from pyrsos.gateway.appfile import AppFile
from pyrsos.gateway.logs import LOGGER
from pyrsos.gateway.registered import may_use, sends_on_calling
from pyrsos.gateway.store import SentRecord, Store, StoredApp, StoreFailed
from pyrsos.state import AppSupport, Phase
from pyrsos.transport.runtime import (
    Answer,
    ChannelChange,
    ReceivedRecord,
    RecordProgress,
    RecordResult,
    Session,
    StationRuntime,
)

IDENTITY = 0x10  # the channel parameter that names the app (spec 5.7)
RECORD_MAX = 4_000  # bytes an app may send at once
WAITING_MAX = 8  # records of one app that are not over
SETTINGS_MAX = 32_768  # bytes
ITEM_MAX = 48_000  # bytes that an app keeps under one name
ITEM_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")

TRANSFER_MAX = 250_000  # bytes that an operator may approve at once
MARGIN = 1.5  # of the time shown to the operator: for repeats
WORK_MS = 5 * 60_000  # a transfer keeps the radio transmitting for this long,
REST_MS = 60_000  # and then lets it cool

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
    transfer: bool = False  # it goes in the time of a transfer, or not at all


@dataclass
class _Transfer:
    """What the operator approved: as much time in one session, away from the calling
    frequencies."""

    session: int
    peer: str
    left_ms: int
    rest: bool = True
    work_ms: int = WORK_MS  # until the radio rests
    rests_until: int = 0  # by the station's clock


class Estimate(NamedTuple):
    ms: int  # on the air, in the mode of the moment, without repeats
    fits: bool  # in what the app has left
    calling: bool | None  # the station is on a calling frequency; None: not known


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
        self.airtime = Airtime(store, runtime.clock)
        self.listeners: list[Callable[[str, dict[str, Any]], object]] = []
        self.place_hz: Callable[[], int | None] = lambda: None  # where Pyrsos works, if known
        self._transfers: dict[int, _Transfer] = {}
        self._waiting: dict[_Sent, _Waiting] = {}  # in order
        self._under_way: dict[tuple[int, int, int], _Sent] = {}  # session, channel, record
        self._cancelled: set[_Sent] = set()  # under way, and withdrawn by their app
        # What an app's records under way in a session still need, in ms.
        self._planned: dict[tuple[int, int | None], int] = {}
        self._spent: dict[int, ProfileRef] = {}  # apps whose time is used up
        self._goes_on: dict[int, int] = {}  # when a waiting record fits, by the station's clock
        store.app_sent_recover()
        for app in store.apps():
            if app.on:
                self._serve(app)
        runtime.on_channel(self._channel)
        runtime.on_record_result(self._result)
        runtime.on_progress(self._progress)
        runtime.on_air(self._on_air)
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
        self._check_number(file)
        if same is None:
            return self.get(self.store.app_add(file))
        if same.ours:
            raise AppRefused("comes_with_the_gateway")
        if not update:
            raise AppRefused("is_an_update")
        return self._update(same, file)

    def bring(self, files: Iterable[AppFile]) -> None:
        """The apps that come with this release of the gateway (decision 0172). A new one is on
        from the start; one that is here gets this release and stays on or off. One that the
        gateway has no longer becomes the operator's own, who may remove it."""
        here = {a.identity: a for a in self.all()}
        for file in files:
            app = here.pop(file.identity, None)
            try:
                if app is None:
                    app = self.turn(self.add(file).id, True)
                elif self.store.app_page(app.id) != file.page:  # its release may be the same
                    self._check_number(file)
                    self._update(app, file)
            except AppRefused as e:  # it is tried again at the next start
                log.warning("app %r, %s, of the gateway: %s", file.name, file.release, e.code)
            if app is not None:
                self.store.app_ours(app.id, True)
        for app in here.values():
            self.store.app_ours(app.id, False)

    def _check_number(self, file: AppFile) -> None:
        number = file.profile.profile_id
        if not may_use(number, file.identity):
            raise AppRefused("not_registered")
        if any(a.profile.profile_id == number and a.identity != file.identity for a in self.all()):
            raise AppRefused("number_in_use")

    def _update(self, same: StoredApp, file: AppFile) -> StoredApp:
        """Another release of an app; its data stays. It may have another number, as when an
        experimental app was registered."""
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
        if found.ours:
            raise AppRefused("comes_with_the_gateway")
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

    # --------------------------------------------------------- time on the air

    def allow_more(self, app: int) -> StoredApp:
        """The operator gives an app as much time again."""
        found = self.get(app)
        self.airtime.allow_more(app)
        self._goes_on.pop(app, None)
        self._tell("changed", {"app": app})
        self._soon()
        return found

    def goes_on_in_ms(self, app: int) -> int | None:
        """For how long a record of ``app`` waits for time on the air; None: none does."""
        at = self._goes_on.get(app)
        return None if at is None else max(0, at - self.runtime.clock.monotonic_ms())

    def _on_air(self, session: int | None, used_by: ProfileRef, ms: int) -> None:
        """Between two bursts: ``ms`` of the last one were an app's in ``session``, or another
        application's. A transfer pays for its own session only."""
        found = next((a for a in self.all() if a.profile == used_by), None)
        if found is None:
            return
        app = found.id
        self._planned[app, session] = max(0, self._planned.get((app, session), 0) - ms)
        transfer = self._transfers.get(app)
        if transfer is not None and transfer.session == session:
            transfer.left_ms -= ms
            transfer.work_ms -= ms
            if transfer.rest and transfer.work_ms <= 0:
                transfer.work_ms = WORK_MS
                transfer.rests_until = self._now() + REST_MS
            self._tell("changed", {"app": app})
            return
        self.airtime.add(app, ms)
        if not self.airtime.left_ms(app) and app not in self._spent and transfer is None:
            log.info("app %r has used its time on the air", found.name)
            self._spent[app] = used_by
            self.runtime.hold(used_by, True)
            self._wake(app, 1)
        self._tell("changed", {"app": app})

    def _needed(self, app: int, in_transfer: bool) -> int:
        """What the records of ``app`` under way still need, in its transfer or beside it."""
        transfer = self._transfers.get(app)
        paid = None if transfer is None else (app, transfer.session)
        return sum(
            ms
            for key, ms in self._planned.items()
            if key[0] == app and (key == paid) == in_transfer
        )

    def _wake(self, app: int, need_ms: int) -> int | None:
        """Looks again when ``app`` may use ``need_ms``, and says when that is."""
        at = self.airtime.free_at(app, need_ms)
        if at is not None:
            scheduler = self.runtime.scheduler
            wait = max(0, at - self.runtime.clock.monotonic_ms())
            scheduler.schedule(scheduler.now_ms + wait, self._pump)
        return at

    def _fits(self, app: int, need_ms: int) -> bool | None:
        """Whether a record that takes ``need_ms`` may start; None: never. The records under
        way still need theirs."""
        need_ms += self._needed(app, False)
        if self.airtime.left_ms(app) >= need_ms:
            if self._goes_on.pop(app, None) is not None:
                self._tell("changed", {"app": app})
            return True
        before = self._goes_on.get(app)
        at = self._wake(app, need_ms) if before is None or before <= self._now() else before
        if at is None:
            return None
        if at != before:
            self._goes_on[app] = at
            self._tell("changed", {"app": app})
        return False

    # ------------------------------------------------------------- a transfer

    def on_calling(self) -> bool | None:
        """Whether the station is on a calling frequency; None: its frequency is not known."""
        hz = self.place_hz()
        return None if hz is None else on_calling(hz)

    def _kept_off(self, app: StoredApp) -> bool:
        """The station is on a calling frequency, where ``app`` sends nothing."""
        return self.on_calling() is True and not sends_on_calling(
            app.profile.profile_id, app.identity
        )

    def transfer(self, app: int) -> _Transfer | None:
        """The one that the operator approved for ``app``, while its session is open and the
        station away from the calling frequencies."""
        transfer = self._transfers.get(app)
        if transfer is None:
            return None
        session = self.runtime.sessions.get(transfer.session)
        if session is None or session.state.phase is Phase.CLOSED or self.on_calling():
            del self._transfers[app]
            return None
        return transfer

    def approve(
        self, app: int, peer: str, size: int, piece: int, away: bool, rest: bool = True
    ) -> int:
        """The operator lets ``app`` send ``size`` bytes to ``peer`` in records of ``piece``, for
        as long as they take. Returns the time, in milliseconds. ``away``: he says that this is
        no calling frequency, for a radio whose frequency is not known. ``rest``: the radio rests
        for ``REST_MS`` after every ``WORK_MS``."""
        ms, _, calling = self.estimate(app, peer, size, piece)
        if calling:
            raise AppRefused("calling_frequency")
        if calling is None and not away:
            raise AppRefused("frequency_not_known")
        session = self._session_with(peer)
        assert session is not None
        allowed_ms = max(round(ms * MARGIN), ms + REST_MS)
        self._transfers[app] = _Transfer(session.key, peer, allowed_ms, rest)
        profile = self._spent.pop(app, None)
        if profile is not None:
            self.runtime.hold(profile, False)
        self._goes_on.pop(app, None)
        self._tell("changed", {"app": app})
        self._soon()
        return ms

    def end_transfer(self, app: int) -> None:
        """What waits in it is not sent; a record that is under way goes on."""
        self.get(app)
        if self._transfers.pop(app, None) is not None:
            self._goes_on.pop(app, None)
            self._tell("changed", {"app": app})
            self._soon()

    def _goes(self, app: int, need_ms: int) -> bool | None:
        """Whether a record of a transfer may start; None: the transfer is over."""
        transfer = self.transfer(app)
        if transfer is None:
            return None
        if transfer.left_ms - self._needed(app, True) < need_ms:
            if any(s.app == app and w[0] == transfer.session for w, s in self._under_way.items()):
                return False  # it may take less than was planned for it
            self._transfers.pop(app)
            return None
        rests_ms = transfer.rests_until - self._now()
        if rests_ms > 0:
            if self._goes_on.get(app) != transfer.rests_until:
                self._goes_on[app] = transfer.rests_until
                self._tell("changed", {"app": app})
                scheduler = self.runtime.scheduler
                scheduler.schedule(scheduler.now_ms + rests_ms, self._pump)
            return False
        if self._goes_on.pop(app, None) is not None:
            self._tell("changed", {"app": app})
        return True

    def _now(self) -> int:
        return self.runtime.clock.monotonic_ms()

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
            if self._kept_off(found):
                raise AppRefused("calling_frequency")
            if sum(s.state in ("queued", "sending") for s in self.store.app_sent(app)) >= (
                WAITING_MAX
            ):
                raise AppRefused("too_many_waiting")
            before, new = self.store.app_send_once(app, key, peer, digest)
            if new:
                transfer = self.transfer(app)
                in_transfer = transfer is not None and transfer.session == session.key
                waiting = _Waiting(found.profile, session.key, data, in_transfer)
                self._waiting[_Sent(before.id, app, key)] = waiting
                self._pump()
                return self.store.app_sent_by_key(app, key) or before, True
        if (before.peer, before.digest) != (peer, digest):
            raise AppRefused("key_used")
        return before, False

    def cancel(self, app: int, key: str) -> SentRecord:
        """The app withdraws a record. One that waits ends at once; for one that is under way the
        outcome follows, since it may have arrived. One that is over stays as it is."""
        self.get(app)
        found = self.store.app_sent_by_key(app, key)
        if found is None:
            raise AppRefused("no_such_record")
        sent = _Sent(found.id, app, key)
        if sent in self._waiting:
            self._over(sent, "not_sent", "cancelled")
            self._soon()
        elif sent not in self._cancelled:
            for where, one in self._under_way.items():
                if one == sent:
                    self._cancelled.add(sent)
                    self.runtime.cancel_record(*where)
                    break
        return self.store.app_sent_by_key(app, key) or found

    def estimate(self, app: int, peer: str, size: int, piece: int = RECORD_MAX) -> Estimate:
        """What ``size`` bytes would take now, in records of ``piece`` bytes, after what the app
        sends already."""
        found = self.get(app)
        if not found.on:
            raise AppRefused("app_off")
        if not 1 <= piece <= RECORD_MAX or not 1 <= size <= TRANSFER_MAX:
            raise AppRefused("record_size")
        session = self._session_with(peer)
        if session is None or session.records_machine is None:
            raise AppRefused("no_session")
        links = self.runtime.channels_to(peer, found.profile)
        channel = next((c.channel for c in links if c.session == session.key), 1)

        def takes(size: int) -> int:
            return self.runtime.record_ms(session.key, channel, size)

        ahead = sum(
            takes(len(waiting.data))
            for waiting in self._waiting.values()
            if (waiting.app, waiting.session) == (found.profile, session.key)
        )
        full, rest = divmod(size, piece)
        need = (full * takes(piece) if full else 0) + (takes(rest) if rest else 0)
        left = self.airtime.left_ms(app) - self._needed(app, False) - ahead
        return Estimate(need, need <= left, self.on_calling())

    # ---------------------------------------------------- what an app keeps

    def item(self, app: int, name: str) -> bytes | None:
        self.get(app)
        return self.store.app_item(app, name)

    def keep_item(self, app: int, name: str, data: bytes) -> None:
        self.get(app)
        if not ITEM_NAME.fullmatch(name):
            raise AppRefused("item_name")
        if len(data) > ITEM_MAX:
            raise AppRefused("too_large")
        if not self.store.set_app_item(app, name, data):
            raise AppRefused("no_room")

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
        for app, profile in list(self._spent.items()):
            if self.airtime.left_ms(app):
                del self._spent[app]
                self.runtime.hold(profile, False)
        held: set[tuple[ProfileRef, int]] = set()
        for sent, waiting in list(self._waiting.items()):
            where = waiting.app, waiting.session
            if self._kept_off(self.get(sent.app)):  # the station went there while it waited
                self._over(sent, "not_sent", "calling_frequency")
                continue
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
            need_ms = self.runtime.record_ms(link.session, link.channel, len(waiting.data))
            fits = (self._goes if waiting.transfer else self._fits)(sent.app, need_ms)
            if fits is None:
                self._over(sent, "not_sent", "transfer_over" if waiting.transfer else "airtime")
                held.discard(where)
            if not fits:
                continue
            self._move(sent, "sending", None)  # before it can be on the air
            record = self.runtime.send_record(link.session, link.channel, waiting.data)
            if record is None:  # larger than the peer takes
                self._over(sent, "not_sent", "record_size")
            else:
                self._under_way[(link.session, link.channel, record)] = sent
                planned = (sent.app, link.session)
                self._planned[planned] = self._planned.get(planned, 0) + need_ms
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

    def _progress(self, progress: RecordProgress) -> None:
        where = progress.session, progress.channel, progress.record_id
        sent = self._under_way.get(where)
        if sent is not None:
            parts = {"held": progress.held, "parts": progress.parts}
            self._tell("progress", {"app": sent.app, "key": sent.key, **parts})

    def _result(self, result: RecordResult) -> None:
        sent = self._under_way.pop((result.session, result.channel, result.record_id), None)
        if sent is not None:
            reason = None if result.reason is None else f"{result.reason:#04x}"
            withdrawn = result.reason in (None, RecordRejectReason.CANCELLED_OR_EXPIRED)
            if withdrawn and result.outcome != "accepted":
                if sent in self._cancelled:
                    reason = "cancelled"
                elif sent.app in self._spent:
                    reason = "airtime"
            self._cancelled.discard(sent)
            if not any(
                s.app == sent.app and w[0] == result.session for w, s in self._under_way.items()
            ):
                self._planned.pop((sent.app, result.session), None)
            self._over(sent, result.outcome, reason)
            self._soon()  # it may have taken less than was planned for it

    def _over(self, sent: _Sent, state: str, reason: str | None) -> None:
        self._waiting.pop(sent, None)
        if not any(s.app == sent.app for s in self._waiting):
            self._goes_on.pop(sent.app, None)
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
