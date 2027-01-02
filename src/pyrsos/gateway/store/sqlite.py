# SPDX-License-Identifier: AGPL-3.0-or-later
"""The gateway's SQLite store (spec 13.4, Guide 3; T5.2).

WAL journal, synchronous=FULL: a committed transaction survives a power cut,
which is what durable acceptance means (spec 7.5). Foreign keys on, and every
write to the Pyrsos-IM inbox is one BEGIN IMMEDIATE transaction that writes
the duplicate entry and the message together; the (peer, UID) primary key of
the duplicate store lets the database itself refuse a second copy, also from
another process.
"""

from __future__ import annotations

import contextlib
import functools
import os
import sqlite3
import stat
import threading
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from pyrsos.apps.im import InboxUnavailable, Message
from pyrsos.apps.im.outbox import OutboxEntry, State
from pyrsos.codec import ProfileRef
from pyrsos.gateway.appfile import AppFile
from pyrsos.gateway.store.migrations import MIGRATIONS
from pyrsos.transport.halves import StoreUnavailable, UsedHalf

BUSY_TIMEOUT_MS = 5_000
MISSED_CALLS = 50  # stations on the list of missed calls
APP_RECORDS = 1_000  # that wait for one app, at most
APP_BYTES = 2_000_000  # that they take
APP_ITEMS = 1_000  # that one app keeps under names of its own, at most
APP_ITEMS_BYTES = 2_000_000  # that they take
APP_SENT = 1_000  # sent records of one app whose keys and outcomes are kept


_PAGE_TOP = 2**63 - 1  # above every SQLite row ID: the first page


class MissedCall(NamedTuple):
    peer: str
    time: int | None  # UTC Unix seconds of the last one; None: the clock was not set
    calls: int


class StoredApp(NamedTuple):
    """An app of the station, without its page (decision 0168)."""

    id: int
    profile: ProfileRef
    identity: bytes
    name: str
    release: str
    author: str
    licence: str
    on: bool
    records: int  # that it is not finished with
    records_bytes: int
    ours: bool = False  # it came with the gateway (decision 0172)
    address: str | None = None  # of its newest file, as it says (decision 0181)
    looks: bool = False  # the operator lets the gateway look there


class AppRecord(NamedTuple):
    id: int
    peer: str
    arrived: int | None  # UTC Unix seconds; None: the clock was not set
    data: bytes


class SentRecord(NamedTuple):
    """A record that an app sent, and what became of it."""

    id: int
    key: str
    peer: str
    digest: bytes
    state: str
    reason: str | None


class StoreError(Exception):
    """The store cannot be opened or its schema is newer than this gateway."""


class StoreFailed(Exception):
    """A store operation failed once the store was open: the database answered
    with an error, such as a full disk, an I/O error or a lock held past the busy
    timeout. A transaction it was in is rolled back (decision 0093)."""


def _signed(uid: int) -> int:
    return uid - (1 << 64) if uid >= 1 << 63 else uid


def _unsigned(uid: int) -> int:
    return uid + (1 << 64) if uid < 0 else uid


_SENT = "id, key, peer, digest, state, reason"


def _texts(file: AppFile) -> tuple[str, ...]:
    return file.name, file.release, file.author, file.licence, file.page


def _serialized[**P, R](method: Callable[P, R]) -> Callable[P, R]:
    """Runs a store method under the store's lock, so one connection is never used
    by two threads at once; a transaction's statements stay together (0057). A
    database error the method does not turn into its own interface's error
    leaves it as StoreFailed, naming the method (decision 0093)."""

    @functools.wraps(method)
    def run(*args: P.args, **kwargs: P.kwargs) -> R:
        store = args[0]
        assert isinstance(store, Store)
        with store._lock:
            try:
                return method(*args, **kwargs)
            except sqlite3.Error as e:
                raise StoreFailed(f"{method.__name__}: {e}") from e

    return run


def _keep_private(path: Path) -> None:
    """The store has the text of messages. A new one is its owner's alone; one that is there
    already is closed to every other user of the computer, and its group stays as it is.
    SQLite gives the files it makes beside the store the store's own permissions."""
    with contextlib.suppress(FileExistsError):
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    for file in (path, Path(f"{path}-wal"), Path(f"{path}-shm")):
        with contextlib.suppress(FileNotFoundError, PermissionError):  # another's file
            mode = stat.S_IMODE(file.stat().st_mode)
            if mode & 0o007:
                file.chmod(mode & ~0o007)


class Store:
    def __init__(self, path: str | Path, fault: Callable[[str], None] | None = None) -> None:
        """Opens (and creates) the store at ``path``. ``fault`` is a test hook
        called at each step of an inbox commit."""
        self._fault = fault or (lambda step: None)
        self._lock = threading.RLock()
        try:
            if str(path) != ":memory:":
                _keep_private(Path(path))
            # The connection may be used from any thread; the store's lock makes
            # sure only one at a time (decisions 0054, 0057).
            self.db = sqlite3.connect(
                str(path),
                isolation_level=None,
                timeout=BUSY_TIMEOUT_MS / 1000,
                check_same_thread=False,
            )
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.execute("PRAGMA foreign_keys=ON")
            self.db.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
            self._migrate()
        except StoreError:
            self.db.close()
            raise
        except (sqlite3.Error, StoreFailed, OSError) as e:
            if hasattr(self, "db"):
                self.db.close()
            raise StoreError(f"cannot open the store at {path}: {e}") from e

    @_serialized
    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ----------------------------------------------------------- schema

    @property
    @_serialized
    def version(self) -> int:
        return int(self.db.execute("PRAGMA user_version").fetchone()[0])

    def _migrate(self) -> None:
        current = self.version
        latest = max(MIGRATIONS)
        if current > latest:
            raise StoreError(f"store schema {current} is newer than this gateway ({latest})")
        for number in range(current + 1, latest + 1):
            self.db.execute("BEGIN IMMEDIATE")
            try:
                # Statements end with ";" at the end of a line; comments never hold one.
                for statement in MIGRATIONS[number].split(";\n"):
                    if statement.strip():
                        self.db.execute(statement)
                self.db.execute(f"PRAGMA user_version={number}")
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    # ------------------------------------------------------ Pyrsos-IM inbox

    @_serialized
    def commit_if_new(self, peer: str, message: Message, arrived_utc_s: int | None) -> bool:
        """Spec 10.3 steps 2 and 3 in one transaction (InboxStore)."""
        uid = _signed(message.uid)
        try:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                cur = self.db.execute(
                    "INSERT OR IGNORE INTO im_duplicate (peer, uid, first_seen) VALUES (?, ?, ?)",
                    (peer, uid, arrived_utc_s),
                )
                if cur.rowcount == 0:
                    self.db.execute("ROLLBACK")
                    return False  # already stored: a duplicate
                self._fault("after_duplicate")
                self.db.execute(
                    "INSERT INTO im_inbox (peer, uid, created, arrived, text)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (peer, uid, message.created, arrived_utc_s, message.text),
                )
                self._fault("after_message")
                self._fault("before_commit")
                self.db.execute("COMMIT")
            except BaseException:
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")
                raise
            self._fault("after_commit")
            return True
        except sqlite3.Error as e:
            raise InboxUnavailable(str(e)) from e

    @_serialized
    def inbox(self, peer: str | None = None) -> list[tuple[str, Message, int | None]]:
        """Stored messages, in display order: created time, then arrival (10.4)."""
        rows = self.db.execute(
            "SELECT peer, uid, created, text, arrived FROM im_inbox"
            + (" WHERE peer = ?" if peer is not None else "")
            + " ORDER BY created, id",
            (peer,) if peer is not None else (),
        ).fetchall()
        return [(p, Message(_unsigned(u), c, t), a) for p, u, c, t, a in rows]

    @_serialized
    def inbox_page(
        self, before: int | None, limit: int
    ) -> list[tuple[int, str, Message, int | None]]:
        """Up to ``limit`` stored messages older than ``before`` (all if None), newest
        first by their store ID. IDs only grow: SQLite gives a new row the largest ID
        plus one, and nothing deletes the newest row, so a page boundary never moves
        and a message arriving while a client pages is newer than every page it
        walks (decision 0081)."""
        rows = self.db.execute(
            "SELECT id, peer, uid, created, text, arrived FROM im_inbox"
            " WHERE id < ? ORDER BY id DESC LIMIT ?",
            (_PAGE_TOP if before is None else before, limit),
        ).fetchall()
        return [(i, p, Message(_unsigned(u), c, t), a) for i, p, u, c, t, a in rows]

    # ----------------------------------------------------- Pyrsos-IM outbox

    @_serialized
    def outbox_add(self, peer: str, message: Message, expires_utc_s: int | None) -> int:
        """Stores a new Queued message, UID included, before any transmission."""
        cur = self.db.execute(
            "INSERT INTO im_outbox (peer, uid, created, text, state, expires)"
            " VALUES (?, ?, ?, ?, 'queued', ?)",
            (peer, _signed(message.uid), message.created, message.text, expires_utc_s),
        )
        assert cur.lastrowid is not None
        return cur.lastrowid

    def _entry(
        self, row: tuple[int, str, int, int, str, str, str | None, int | None]
    ) -> OutboxEntry:
        i, peer, uid, created, text, state, reason, expires = row
        return OutboxEntry(
            i, peer, Message(_unsigned(uid), created, text), State(state), reason, expires
        )

    _COLUMNS = "id, peer, uid, created, text, state, reason, expires"

    @_serialized
    def outbox_entry(self, entry_id: int) -> OutboxEntry:
        row = self.db.execute(
            f"SELECT {self._COLUMNS} FROM im_outbox WHERE id = ?", (entry_id,)
        ).fetchone()
        return self._entry(row)

    @_serialized
    def outbox_open(self) -> list[OutboxEntry]:
        rows = self.db.execute(
            f"SELECT {self._COLUMNS} FROM im_outbox"
            " WHERE state IN ('queued', 'sending', 'pending_retry') ORDER BY id"
        ).fetchall()
        return [self._entry(r) for r in rows]

    @_serialized
    def outbox_page(self, before: int | None, limit: int) -> list[OutboxEntry]:
        """As inbox_page, for the outbox (decision 0081)."""
        rows = self.db.execute(
            f"SELECT {self._COLUMNS} FROM im_outbox WHERE id < ? ORDER BY id DESC LIMIT ?",
            (_PAGE_TOP if before is None else before, limit),
        ).fetchall()
        return [self._entry(r) for r in rows]

    @_serialized
    def outbox_all(self) -> list[OutboxEntry]:
        rows = self.db.execute(f"SELECT {self._COLUMNS} FROM im_outbox ORDER BY id").fetchall()
        return [self._entry(r) for r in rows]

    @_serialized
    def outbox_move(
        self,
        entry_id: int,
        to: State,
        allowed: tuple[State, ...],
        reason: str | None = None,
        also_failed_by: str | None = None,
    ) -> bool:
        """One conditional update: the move happens only from an allowed state,
        so concurrent events cannot leave a result that depends on their order."""
        states = ", ".join(f"'{s.value}'" for s in allowed)
        cur = self.db.execute(
            f"UPDATE im_outbox SET state = ?, reason = ? WHERE id = ?"
            f" AND (state IN ({states}) OR (state = 'failed' AND reason IS ? AND ? IS NOT NULL))",
            (to.value, reason, entry_id, also_failed_by, also_failed_by),
        )
        return cur.rowcount == 1

    @_serialized
    def outbox_recover(self) -> int:
        cur = self.db.execute(
            "UPDATE im_outbox SET state = 'pending_retry'"
            " WHERE state IN ('queued', 'sending', 'pending_retry')"
        )
        return cur.rowcount

    @_serialized
    def outbox_by_key(self, client: int, key: str) -> int | None:
        """The outbox entry a client's idempotency key already named, or None."""
        row = self.db.execute(
            "SELECT outbox FROM api_idempotency WHERE client = ? AND key = ?", (client, key)
        ).fetchone()
        return None if row is None else int(row[0])

    @_serialized
    def outbox_add_once(
        self, client: int, key: str, peer: str, message: Message, expires_utc_s: int | None
    ) -> tuple[int, bool]:
        """Stores a new Queued message and its idempotency key in one transaction,
        or, if the key was used before by this client, stores nothing and returns
        the message it created. Returns (entry id, created now). A database
        error leaves it as StoreFailed with nothing stored."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute(
                "SELECT outbox FROM api_idempotency WHERE client = ? AND key = ?",
                (client, key),
            ).fetchone()
            if row is not None:
                self.db.execute("ROLLBACK")
                return int(row[0]), False
            cur = self.db.execute(
                "INSERT INTO im_outbox (peer, uid, created, text, state, expires, client)"
                " VALUES (?, ?, ?, ?, 'queued', ?, ?)",
                (
                    peer,
                    _signed(message.uid),
                    message.created,
                    message.text,
                    expires_utc_s,
                    client,
                ),
            )
            assert cur.lastrowid is not None
            self.db.execute(
                "INSERT INTO api_idempotency (client, key, outbox) VALUES (?, ?, ?)",
                (client, key, cur.lastrowid),
            )
            self.db.execute("COMMIT")
            return cur.lastrowid, True
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    @_serialized
    def outbox_open_count(self, client: int) -> int:
        row = self.db.execute(
            "SELECT count(*) FROM im_outbox WHERE client = ?"
            " AND state IN ('queued', 'sending', 'pending_retry')",
            (client,),
        ).fetchone()
        return int(row[0])

    # ---------------------------------------------------------- API clients

    @_serialized
    def client_add(self, name: str, role: str, token_hash: str, created_utc_s: int | None) -> int:
        cur = self.db.execute(
            "INSERT INTO api_client (name, role, token_hash, created) VALUES (?, ?, ?, ?)",
            (name, role, token_hash, created_utc_s),
        )
        assert cur.lastrowid is not None
        return cur.lastrowid

    @_serialized
    def client_issue(
        self, name: str, role: str, token_hash: str, created_utc_s: int | None
    ) -> bool:
        """A new client, or a new token for one whose token was revoked; False if the
        name's token works."""
        cur = self.db.execute(
            "INSERT INTO api_client (name, role, token_hash, created) VALUES (?, ?, ?, ?)"
            " ON CONFLICT (name) DO UPDATE SET role = excluded.role,"
            " token_hash = excluded.token_hash, created = excluded.created, used = NULL"
            " WHERE token_hash LIKE 'revoked:%'",
            (name, role, token_hash, created_utc_s),
        )
        return cur.rowcount == 1

    @_serialized
    def clients(self) -> list[tuple[int, str, str]]:
        """(id, name, role) of every client whose token was not revoked, oldest first."""
        rows = self.db.execute(
            "SELECT id, name, role FROM api_client"
            " WHERE token_hash NOT LIKE 'revoked:%' ORDER BY id"
        )
        return [(int(i), str(name), str(role)) for i, name, role in rows]

    @_serialized
    def client_times(self) -> dict[str, tuple[int | None, int | None]]:
        """For each client's name, when its token was made and when it was last used, in
        UTC seconds; None: not known."""
        rows = self.db.execute("SELECT name, created, used FROM api_client")
        return {str(name): (created, used) for name, created, used in rows}

    @_serialized
    def client_used(self, client: int, utc_s: int | None) -> None:
        self.db.execute("UPDATE api_client SET used = ? WHERE id = ?", (utc_s, client))

    @_serialized
    def client_by_token(self, token_hash: str) -> tuple[int, str, str] | None:
        """(id, name, role) of the client with this token hash, or None."""
        row = self.db.execute(
            "SELECT id, name, role FROM api_client WHERE token_hash = ?", (token_hash,)
        ).fetchone()
        return None if row is None else (int(row[0]), str(row[1]), str(row[2]))

    @_serialized
    def client_by_name(self, name: str) -> tuple[int, str, str] | None:
        """(id, name, role) of the client with this name, revoked or not, or None."""
        row = self.db.execute(
            "SELECT id, name, role FROM api_client WHERE name = ?", (name,)
        ).fetchone()
        return None if row is None else (int(row[0]), str(row[1]), str(row[2]))

    @_serialized
    def client_revoke(self, name: str) -> bool:
        """The client's token stops working; its past submissions stay attributed."""
        cur = self.db.execute(
            "UPDATE api_client SET token_hash = 'revoked:' || id WHERE name = ?", (name,)
        )
        return cur.rowcount == 1

    # --------------------------------------- the working frequency (decision 0119)

    @_serialized
    def working_frequency(self) -> tuple[int | None, str | None]:
        """The dial the operator chose for the station and the radio's mode there; None:
        none was ever chosen, or the radio could not say."""
        row = self.db.execute("SELECT dial_hz, mode FROM working_frequency").fetchone()
        return (None, None) if row is None else (int(row[0]), row[1])

    @_serialized
    def narrow_only(self) -> bool:
        """The modem keeps to its narrow modes on that frequency (decisions 0132, 0137)."""
        row = self.db.execute("SELECT narrow_only FROM working_frequency").fetchone()
        return row is not None and bool(row[0])

    @_serialized
    def set_working_frequency(
        self, dial_hz: int, mode: str | None, narrow_only: bool = False
    ) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO working_frequency (only, dial_hz, mode, narrow_only)"
            " VALUES (1, ?, ?, ?)",
            (dial_hz, mode, int(narrow_only)),
        )

    @_serialized
    def paused(self) -> bool:
        """The operator paused the station (decision 0130)."""
        return self.db.execute("SELECT 1 FROM paused").fetchone() is not None

    @_serialized
    def set_paused(self, paused: bool) -> None:
        if paused:
            self.db.execute("INSERT OR IGNORE INTO paused (only) VALUES (1)")
        else:
            self.db.execute("DELETE FROM paused")

    @_serialized
    def on_network(self) -> bool:
        """The operator opened the gateway to the local network (decision 0146)."""
        return self.db.execute("SELECT 1 FROM on_network").fetchone() is not None

    @_serialized
    def set_on_network(self, open_: bool) -> None:
        if open_:
            self.db.execute("INSERT OR IGNORE INTO on_network (only) VALUES (1)")
        else:
            self.db.execute("DELETE FROM on_network")

    @_serialized
    def untested_confirmed(self) -> bool:
        """The operator knows that his system is not tested with a radio (decision 0182)."""
        return self.db.execute("SELECT 1 FROM untested_system").fetchone() is not None

    @_serialized
    def confirm_untested(self) -> None:
        self.db.execute("INSERT OR IGNORE INTO untested_system (only) VALUES (1)")

    @_serialized
    def levels(self) -> tuple[int | None, int | None]:
        """The sound card's transmit and receive levels in percent (decision 0132);
        None: the operator never set it."""
        row = self.db.execute("SELECT transmit, receive FROM levels").fetchone()
        return (None, None) if row is None else (row[0], row[1])

    @_serialized
    def set_levels(self, transmit: int | None, receive: int | None) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO levels (only, transmit, receive) VALUES (1, ?, ?)",
            (transmit, receive),
        )

    @_serialized
    def card_place(self, saved: str) -> str | None:
        """Where the sound card that the station file has at ``saved`` is now, if the
        operator said so (decision 0141)."""
        row = self.db.execute("SELECT place FROM card_place WHERE saved = ?", (saved,)).fetchone()
        return None if row is None else str(row[0])

    @_serialized
    def set_card_place(self, saved: str, place: str) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO card_place (only, saved, place) VALUES (1, ?, ?)",
            (saved, place),
        )

    # --------------------------------- the station's own beacons (decision 0148)

    @_serialized
    def beacons(self) -> bool | None:
        """Whether the station sends beacons; None: the operator never chose."""
        row = self.db.execute("SELECT sent FROM beacons").fetchone()
        return None if row is None else bool(row[0])

    @_serialized
    def set_beacons(self, sent: bool) -> None:
        self.db.execute(
            "INSERT INTO beacons (only, sent) VALUES (1, ?)"
            " ON CONFLICT (only) DO UPDATE SET sent = excluded.sent",
            (int(sent),),
        )

    @_serialized
    def locator(self) -> str | None:
        """Where the station is, if its operator has told (decision 0171)."""
        row = self.db.execute("SELECT locator FROM place").fetchone()
        return None if row is None else str(row[0])

    @_serialized
    def set_locator(self, locator: str | None) -> None:
        if locator is None:
            self.db.execute("DELETE FROM place")
        else:
            self.db.execute(
                "INSERT OR REPLACE INTO place (only, locator) VALUES (1, ?)", (locator,)
            )

    @_serialized
    def callsign_parts(self) -> tuple[str, str] | None:
        """The prefix and the suffix that the operator chose (decision 0175)."""
        row = self.db.execute("SELECT prefix, suffix FROM callsign_parts").fetchone()
        return None if row is None else (str(row[0]), str(row[1]))

    @_serialized
    def set_callsign_parts(self, prefix: str, suffix: str) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO callsign_parts (only, prefix, suffix) VALUES (1, ?, ?)",
            (prefix, suffix),
        )

    @_serialized
    def moves_by_itself(self) -> bool:
        """Whether the station goes along with a QSY inside its band (decision 0170)."""
        row = self.db.execute("SELECT by_itself FROM moves").fetchone()
        return row is not None and bool(row[0])

    @_serialized
    def set_moves_by_itself(self, by_itself: bool) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO moves (only, by_itself) VALUES (1, ?)", (int(by_itself),)
        )

    @_serialized
    def last_beacon(self) -> int | None:
        """When the last beacon was on the air, in UTC seconds; None: none, or unknown."""
        row = self.db.execute("SELECT last FROM beacons").fetchone()
        return None if row is None else row[0]

    @_serialized
    def set_last_beacon(self, utc_s: int | None) -> None:
        self.db.execute("UPDATE beacons SET last = ?", (utc_s,))

    # ------------------------------------------ newer versions (decision 0149)

    @_serialized
    def looks_daily(self) -> bool:
        """Whether the gateway looks for a newer version once a day: yes, until the operator
        turns it off."""
        row = self.db.execute("SELECT daily FROM newer_version").fetchone()
        return row is None or bool(row[0])

    @_serialized
    def set_looks_daily(self, daily: bool) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO newer_version (only, daily) VALUES (1, ?)", (int(daily),)
        )

    # ------------------------------------------------------ apps (decision 0168)

    @_serialized
    def apps(self) -> list[StoredApp]:
        """In the order they were added."""
        rows = self.db.execute(
            "SELECT app.id, profile, version, identity, name, release, author, licence, running,"
            " count(r.id), coalesce(sum(length(r.data)), 0), ours,"
            " address, looks"
            " FROM app LEFT JOIN app_record r ON r.app = app.id GROUP BY app.id ORDER BY app.id"
        )
        return [
            StoredApp(
                i,
                ProfileRef(p, v),
                ident,
                a,
                b,
                c,
                d,
                bool(on),
                n,
                size,
                bool(ours),
                at,
                bool(look),
            )
            for i, p, v, ident, a, b, c, d, on, n, size, ours, at, look in rows
        ]

    @_serialized
    def app_page(self, app: int) -> str | None:
        row = self.db.execute("SELECT page FROM app WHERE id = ?", (app,)).fetchone()
        return None if row is None else str(row[0])

    @_serialized
    def app_add(self, file: AppFile) -> int:
        """A new app, which is off. Its number and its identity must be free."""
        cur = self.db.execute(
            "INSERT INTO app (profile, version, identity, name, release, author, licence, page,"
            " address) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                file.profile.profile_id,
                file.profile.version,
                file.identity,
                *_texts(file),
                file.update,
            ),
        )
        assert cur.lastrowid is not None
        return cur.lastrowid

    @_serialized
    def app_update(self, app: int, file: AppFile) -> None:
        """Another release of ``app``; its data stays. If it names another address, the operator
        has not allowed that one."""
        self.db.execute(
            "UPDATE app SET profile = ?, version = ?, name = ?, release = ?, author = ?,"
            " licence = ?, page = ?, looks = looks AND address IS ?, address = ? WHERE id = ?",
            (
                file.profile.profile_id,
                file.profile.version,
                *_texts(file),
                file.update,
                file.update,
                app,
            ),
        )

    @_serialized
    def app_looks(self, app: int, looks: bool) -> None:
        """Whether the gateway may look for newer files of ``app`` at its address."""
        self.db.execute("UPDATE app SET looks = ? WHERE id = ?", (int(looks), app))

    @_serialized
    def app_ours(self, app: int, ours: bool) -> None:
        """Whether ``app`` comes with the gateway."""
        self.db.execute("UPDATE app SET ours = ? WHERE id = ?", (int(ours), app))

    @_serialized
    def app_turn(self, app: int, on: bool) -> None:
        self.db.execute("UPDATE app SET running = ? WHERE id = ?", (int(on), app))

    @_serialized
    def app_remove(self, app: int) -> None:
        """The app and everything kept for it."""
        self.db.execute("DELETE FROM app WHERE id = ?", (app,))

    @_serialized
    def app_settings(self, app: int) -> str:
        return str(self.db.execute("SELECT settings FROM app WHERE id = ?", (app,)).fetchone()[0])

    @_serialized
    def set_app_settings(self, app: int, settings: str) -> None:
        self.db.execute("UPDATE app SET settings = ? WHERE id = ?", (settings, app))

    @_serialized
    def app_items(self, app: int) -> list[tuple[str, int]]:
        """What ``app`` keeps under names of its own: each name, and how many bytes."""
        rows = self.db.execute(
            "SELECT name, length(data) FROM app_item WHERE app = ? ORDER BY name", (app,)
        )
        return [(str(name), int(size)) for name, size in rows]

    @_serialized
    def app_item(self, app: int, name: str) -> bytes | None:
        row = self.db.execute(
            "SELECT data FROM app_item WHERE app = ? AND name = ?", (app, name)
        ).fetchone()
        return None if row is None else bytes(row[0])

    @_serialized
    def set_app_item(self, app: int, name: str, data: bytes) -> bool:
        """Keeps ``data`` in place of what had this name; False if there is no room for it."""
        cur = self.db.execute(
            "INSERT OR REPLACE INTO app_item (app, name, data) SELECT ?, ?, ?"
            " WHERE (SELECT count(*) < ? AND coalesce(sum(length(data)), 0) + ? <= ?"
            " FROM app_item WHERE app = ? AND name != ?)",
            (app, name, data, APP_ITEMS, len(data), APP_ITEMS_BYTES, app, name),
        )
        return cur.rowcount == 1

    @_serialized
    def forget_app_item(self, app: int, name: str) -> None:
        self.db.execute("DELETE FROM app_item WHERE app = ? AND name = ?", (app, name))

    @_serialized
    def app_keep(self, app: int, peer: str, data: bytes, arrived_utc_s: int | None) -> int | None:
        """Keeps a record for ``app``; None if there is no room for it."""
        cur = self.db.execute(
            "INSERT INTO app_record (app, peer, arrived, data) SELECT ?, ?, ?, ?"
            " WHERE (SELECT count(*) < ? AND coalesce(sum(length(data)), 0) + ? <= ?"
            " FROM app_record WHERE app = ?)",
            (app, peer, arrived_utc_s, data, APP_RECORDS, len(data), APP_BYTES, app),
        )
        return cur.lastrowid if cur.rowcount == 1 else None

    @_serialized
    def app_records(self, app: int, after: int, limit: int) -> list[AppRecord]:
        """Those ``app`` is not finished with, oldest first, that came after ``after``."""
        rows = self.db.execute(
            "SELECT id, peer, arrived, data FROM app_record WHERE app = ? AND id > ?"
            " ORDER BY id LIMIT ?",
            (app, after, limit),
        )
        return [AppRecord(*row) for row in rows]

    @_serialized
    def app_finished(self, app: int, record: int | None) -> int:
        """Forgets a record of ``app``, or all for None; returns how many."""
        return self.db.execute(
            "DELETE FROM app_record WHERE app = ? AND (? IS NULL OR id = ?)",
            (app, record, record),
        ).rowcount

    @_serialized
    def app_send_once(
        self, app: int, key: str, peer: str, digest: bytes
    ) -> tuple[SentRecord, bool]:
        """Keeps the key of a record to send, or finds what it named before; and whether it is
        new. The oldest that are over make room."""
        new = (
            self.db.execute(
                "INSERT OR IGNORE INTO app_sent (app, key, peer, digest, state)"
                " VALUES (?, ?, ?, ?, 'queued')",
                (app, key, peer, digest),
            ).rowcount
            == 1
        )
        if new:
            self.db.execute(
                "DELETE FROM app_sent WHERE app = ? AND state NOT IN ('queued', 'sending')"
                " AND id <= (SELECT max(id) FROM app_sent WHERE app = ?) - ?",
                (app, app, APP_SENT),
            )
        row = self.db.execute(
            f"SELECT {_SENT} FROM app_sent WHERE app = ? AND key = ?", (app, key)
        ).fetchone()
        return SentRecord(*row), new

    @_serialized
    def app_sent(self, app: int, limit: int = APP_SENT) -> list[SentRecord]:
        """The last ones ``app`` sent, newest first."""
        rows = self.db.execute(
            f"SELECT {_SENT} FROM app_sent WHERE app = ? ORDER BY id DESC LIMIT ?", (app, limit)
        )
        return [SentRecord(*row) for row in rows]

    @_serialized
    def app_sent_by_key(self, app: int, key: str) -> SentRecord | None:
        row = self.db.execute(
            f"SELECT {_SENT} FROM app_sent WHERE app = ? AND key = ?", (app, key)
        ).fetchone()
        return None if row is None else SentRecord(*row)

    @_serialized
    def app_sent_move(self, sent: int, state: str, reason: str | None) -> None:
        """From a state that is not the last one only."""
        self.db.execute(
            "UPDATE app_sent SET state = ?, reason = ? WHERE id = ?"
            " AND state IN ('queued', 'sending')",
            (state, reason, sent),
        )

    @_serialized
    def app_sent_recover(self) -> None:
        """After a restart nothing is under way: what waited never left, and what was being sent
        may have arrived. The data is gone with the last run."""
        self.db.execute(
            "UPDATE app_sent SET reason = 'restart', state ="
            " CASE state WHEN 'queued' THEN 'not_sent' ELSE 'delivery_unknown' END"
            " WHERE state IN ('queued', 'sending')"
        )

    @_serialized
    def app_air_add(self, app: int, at_utc_s: int | None, ms: int, forget_before: int) -> None:
        """``ms`` on the air for ``app``; what is older than ``forget_before`` goes."""
        self.db.execute("DELETE FROM app_air WHERE at < ?", (forget_before,))
        self.db.execute("INSERT INTO app_air (app, at, ms) VALUES (?, ?, ?)", (app, at_utc_s, ms))

    @_serialized
    def app_air(self) -> list[tuple[int, int | None, int]]:
        """(app, UTC Unix seconds or None, milliseconds), as they came."""
        return list(self.db.execute("SELECT app, at, ms FROM app_air ORDER BY rowid"))

    # ------------------------------- calls from other stations (decision 0139)

    @_serialized
    def answering(self) -> tuple[bool | None, bool]:
        """Whether the station answers calls by itself, None: the operator never chose;
        and whether the page sounds while a call waits."""
        row = self.db.execute("SELECT automatic, ring FROM answering").fetchone()
        return (None, False) if row is None else (bool(row[0]), bool(row[1]))

    @_serialized
    def set_answering(self, automatic: bool, ring: bool) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO answering (only, automatic, ring) VALUES (1, ?, ?)",
            (int(automatic), int(ring)),
        )

    @_serialized
    def add_missed_call(self, peer: str, time: int | None) -> None:
        """One entry for each station, with its last call; the oldest make room."""
        self.db.execute(
            "INSERT OR REPLACE INTO missed_call (id, peer, time, calls)"
            " SELECT coalesce(max(id), 0) + 1, :peer, :time,"
            " coalesce(max(CASE WHEN peer = :peer THEN calls END), 0) + 1 FROM missed_call",
            {"peer": peer, "time": time},
        )
        self.db.execute(
            "DELETE FROM missed_call WHERE id NOT IN"
            " (SELECT id FROM missed_call ORDER BY id DESC LIMIT ?)",
            (MISSED_CALLS,),
        )

    @_serialized
    def missed_calls(self) -> list[MissedCall]:
        """Newest first."""
        rows = self.db.execute("SELECT peer, time, calls FROM missed_call ORDER BY id DESC")
        return [MissedCall(*row) for row in rows]

    @_serialized
    def forget_missed_call(self, peer: str) -> bool:
        return self.db.execute("DELETE FROM missed_call WHERE peer = ?", (peer,)).rowcount == 1

    # ------------------------------------------- Session ID halves (spec 4.2)

    @_serialized
    def client_revoke_prefix(self, prefix: str) -> int:
        """Revokes every client whose name starts with ``prefix``; returns how many."""
        cur = self.db.execute(
            "UPDATE api_client SET token_hash = 'revoked:' || id"
            " WHERE substr(name, 1, ?) = ? AND token_hash NOT LIKE 'revoked:%'",
            (len(prefix), prefix),
        )
        return cur.rowcount

    @_serialized
    def discovery_sequence(self) -> int | None:
        try:
            row = self.db.execute("SELECT next FROM discovery_sequence").fetchone()
        except sqlite3.Error as e:
            raise StoreUnavailable(str(e)) from e
        return None if row is None else int(row[0])

    @_serialized
    def keep_discovery_sequence(self, sequence: int) -> None:
        try:
            self.db.execute(
                "INSERT OR REPLACE INTO discovery_sequence (only, next) VALUES (1, ?)",
                (sequence,),
            )
        except sqlite3.Error as e:
            raise StoreUnavailable(str(e)) from e

    @_serialized
    def load_halves(self, since_utc_s: int | None) -> list[UsedHalf]:
        try:
            rows = self.db.execute(
                "SELECT peer, initiator, half, used FROM session_half"
                " WHERE used IS NULL OR ? IS NULL OR used >= ?",
                (since_utc_s, since_utc_s),
            ).fetchall()
        except sqlite3.Error as e:
            raise StoreUnavailable(str(e)) from e
        return [UsedHalf(p, bool(i), h, u) for p, i, h, u in rows]

    @_serialized
    def save_half(self, used: UsedHalf) -> None:
        try:
            self.db.execute(
                "INSERT OR REPLACE INTO session_half (peer, initiator, half, used)"
                " VALUES (?, ?, ?, ?)",
                (used.peer, int(used.initiator), used.half, used.utc_s),
            )
        except sqlite3.Error as e:
            raise StoreUnavailable(str(e)) from e

    @_serialized
    def delete_half(self, used: UsedHalf) -> None:
        try:
            self.db.execute(
                "DELETE FROM session_half WHERE peer = ? AND initiator = ? AND half = ?",
                (used.peer, int(used.initiator), used.half),
            )
        except sqlite3.Error as e:
            raise StoreUnavailable(str(e)) from e
