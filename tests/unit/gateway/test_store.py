# SPDX-License-Identifier: AGPL-3.0-or-later
"""The gateway store: schema, the atomic inbox commit, and the Session ID half
history (spec 4.2, 10.3, 13.4; decision 0050; T5.2).

The crash, race and restart tests run the store in separate processes
(tests/store_child.py), so a crash is a real one and a restart is a new process.
"""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from pyrsos.apps.im import ImReject, Inbox, Message, encode_message
from pyrsos.gateway.store import Store, StoreError
from pyrsos.gateway.store.migrations import MIGRATIONS
from pyrsos.transport.halves import HalfHistory, UsedHalf
from tests.store_child import MESSAGE, PEER

ROOT = Path(__file__).resolve().parents[3]


def child(*args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": f"{ROOT / 'src'}{os.pathsep}{ROOT}"}
    return subprocess.run(
        [sys.executable, "-m", "tests.store_child", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def counts(path: Path) -> tuple[int, int]:
    db = sqlite3.connect(path)
    try:
        dup = db.execute("SELECT count(*) FROM im_duplicate").fetchone()[0]
        inbox = db.execute("SELECT count(*) FROM im_inbox").fetchone()[0]
        return dup, inbox
    finally:
        db.close()


# ------------------------------------------------------------------- schema


def test_a_new_store_is_migrated_once_and_runs_durably(tmp_path: Path) -> None:
    path = tmp_path / "gw.sqlite3"
    store = Store(path)
    assert store.version == max(MIGRATIONS)
    assert store.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert store.db.execute("PRAGMA synchronous").fetchone()[0] == 2  # FULL
    assert store.db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    store.commit_if_new(PEER, MESSAGE, None)
    store.close()
    with Store(path) as again:  # reopening applies nothing twice and keeps the data
        assert again.version == max(MIGRATIONS) and len(again.inbox()) == 1
    store.close()


def test_a_store_from_a_newer_gateway_or_unreadable_is_refused(tmp_path: Path) -> None:
    newer = tmp_path / "newer.sqlite3"
    db = sqlite3.connect(newer)
    db.execute(f"PRAGMA user_version={max(MIGRATIONS) + 1}")
    db.close()
    with pytest.raises(StoreError, match="newer"):
        Store(newer)
    junk = tmp_path / "junk.sqlite3"
    junk.write_bytes(b"not a database" * 100)
    with pytest.raises(StoreError, match="cannot open"):
        Store(junk)


def test_a_failing_migration_leaves_the_schema_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pyrsos.gateway.store import sqlite as module

    monkeypatch.setattr(module, "MIGRATIONS", {**MIGRATIONS, 2: "CREATE TABLE x (a); NOT SQL"})
    path = tmp_path / "gw.sqlite3"
    with pytest.raises(StoreError):
        Store(path)
    db = sqlite3.connect(path)
    assert db.execute("PRAGMA user_version").fetchone()[0] == 1  # 1 applied, 2 rolled back
    assert db.execute("SELECT count(*) FROM sqlite_master WHERE name = 'x'").fetchone()[0] == 0
    db.close()


# ---------------------------------------------------- the atomic inbox commit


def test_store_once_then_duplicate(tmp_path: Path) -> None:
    store = Store(tmp_path / "gw.sqlite3")
    assert store.commit_if_new(PEER, MESSAGE, 100) is True
    assert store.commit_if_new(PEER, MESSAGE, 200) is False
    assert store.commit_if_new("SV1TEU", MESSAGE, 300) is True  # the same UID from another peer
    assert store.inbox(PEER) == [(PEER, MESSAGE, 100)]
    top = Message((1 << 64) - 1, 0, "max UID")
    store.commit_if_new(PEER, top, None)
    assert store.inbox(PEER)[0] == (PEER, top, None)  # created 0 sorts first; the UID survives
    store.close()


def test_a_failed_commit_stores_nothing_and_rejects_0x93(tmp_path: Path) -> None:
    def disk_full(step: str) -> None:
        if step == "after_message":
            raise sqlite3.OperationalError("database or disk is full")

    path = tmp_path / "gw.sqlite3"
    with Store(path, fault=disk_full) as store:
        answer = (inbox := Inbox(store)).receive(PEER, encode_message(MESSAGE), 100)
    assert (answer.accepted, answer.reason) == (False, ImReject.STORAGE_FAILURE)
    assert counts(path) == (0, 0)
    assert inbox.log[-1].outcome == "rejected"


@pytest.mark.parametrize(
    "step", ["after_duplicate", "after_message", "before_commit", "after_commit"]
)
def test_a_crash_at_any_step_keeps_both_rows_or_neither(tmp_path: Path, step: str) -> None:
    path = tmp_path / "gw.sqlite3"
    Store(path).close()
    done = child("crash", str(path), step)
    assert done.returncode == 9, done.stderr
    expected = (1, 1) if step == "after_commit" else (0, 0)
    assert counts(path) == expected  # never a message without its entry, or the reverse
    with Store(path) as store:
        assert store.commit_if_new(PEER, MESSAGE, None) is (step != "after_commit")


def test_two_processes_storing_the_same_message_store_it_once(tmp_path: Path) -> None:
    for round_ in range(3):
        path, go = tmp_path / f"race{round_}.sqlite3", tmp_path / f"go{round_}"
        Store(path).close()
        env = {**os.environ, "PYTHONPATH": f"{ROOT / 'src'}{os.pathsep}{ROOT}"}
        procs = [
            subprocess.Popen(
                [sys.executable, "-m", "tests.store_child", "race", str(path), str(go)],
                cwd=ROOT,
                env=env,
                stdout=subprocess.PIPE,
                text=True,
            )
            for _ in range(2)
        ]
        go.touch()
        results = sorted(p.communicate(timeout=60)[0].strip() for p in procs)
        assert results == ["duplicate", "new"]
        assert counts(path) == (1, 1)


# ------------------------------------------- Session ID halves (spec 4.2)


class Clock:
    def __init__(self, utc: int | None = 1_800_000_000) -> None:
        self.mono, self.utc = 0, utc

    def monotonic_ms(self) -> int:
        return self.mono

    def utc_s(self) -> int | None:
        return self.utc


def test_halves_written_by_one_process_bind_the_next(tmp_path: Path) -> None:
    path = tmp_path / "gw.sqlite3"
    Store(path).close()
    done = child("halves", str(path), "DL1ABC", "777")  # every half but 777, then exit
    assert done.returncode == 0, done.stderr
    clock = Clock()
    with Store(path) as store:
        history = HalfHistory(clock.monotonic_ms, clock.utc_s, store)
    used = history.used("DL1ABC", True)
    assert len(used) == 0xFFFE and 777 not in used
    assert history.used("DL1ABC", False) == set() and history.used("SV9XXX", True) == set()


def test_ages_with_and_without_a_clock(tmp_path: Path) -> None:
    store = Store(tmp_path / "gw.sqlite3")
    day = 24 * 3600
    now = 1_800_000_000
    store.save_half(UsedHalf("P", True, 1, now - 3600))  # an hour old: 23 h left
    store.save_half(UsedHalf("P", True, 2, now - day - 1))  # past the horizon
    store.save_half(UsedHalf("P", True, 3, None))  # time unknown: a full horizon from restart
    clock = Clock(now)
    history = HalfHistory(clock.monotonic_ms, clock.utc_s, store)
    assert history.used("P", True) == {1, 3}
    clock.mono = 23 * 3600 * 1000
    assert history.used("P", True) == {3}
    clock.mono = day * 1000
    assert history.used("P", True) == set()
    blind = Clock(None)  # no clock now: every stored half gets a full horizon
    assert HalfHistory(blind.monotonic_ms, blind.utc_s, store).used("P", True) == {1, 2, 3}
    assert store.prune_halves(now - day) == 1  # only the one known to be old
    store.close()


def test_recording_writes_through_and_times_out_in_memory(tmp_path: Path) -> None:
    store = Store(tmp_path / "gw.sqlite3")
    clock = Clock(None)
    history = HalfHistory(clock.monotonic_ms, clock.utc_s, store)
    history.record("P", False, 42)
    assert store.load_halves(None) == [UsedHalf("P", False, 42, None)]
    assert history.used("P", False) == {42}
    memory = HalfHistory(clock.monotonic_ms, clock.utc_s)  # no store at all
    memory.record("P", True, 5)
    clock.mono = history.horizon_ms
    assert memory.used("P", True) == set() and not memory.blocked() and memory.blocked_for_s() == 0
    store.close()


def test_a_store_that_fails_mid_use_reports_it() -> None:
    from pyrsos.transport.halves import StoreUnavailable

    store = Store(":memory:")
    store.close()
    with pytest.raises(StoreUnavailable):
        store.load_halves(None)
    with pytest.raises(StoreUnavailable):
        store.save_half(UsedHalf("P", True, 1, None))


def test_the_inbox_as_a_runtime_record_handler(tmp_path: Path) -> None:
    from pyrsos.codec import ProfileRef
    from pyrsos.transport.runtime import ReceivedRecord

    with Store(tmp_path / "gw.sqlite3") as store:
        inbox = Inbox(store, max_text=11)
        record = ReceivedRecord(1, PEER, 1, ProfileRef(1, 1), 0, encode_message(MESSAGE))
        assert inbox.on_record(record).accepted
        long = ReceivedRecord(
            1, PEER, 1, ProfileRef(1, 1), 1, encode_message(Message(2, 0, "x" * 12))
        )
        answer = inbox.on_record(long)
        assert (answer.accepted, answer.reason) == (False, ImReject.TEXT_TOO_LONG)


def test_a_clock_far_ahead_of_the_stored_halves_is_not_trusted(tmp_path: Path) -> None:
    # Decision 0052: a clock more than the horizon ahead of the newest stored half
    # cannot be told from a station that was off that long; every half then gets
    # a full horizon from the restart, and nothing is refused.
    store = Store(tmp_path / "gw.sqlite3")
    t = 1_800_000_000
    store.save_half(UsedHalf("P", True, 7, t))
    store.save_half(UsedHalf("P", True, 8, t - 3600))
    ahead = Clock(t + 2 * 24 * 3600)
    history = HalfHistory(ahead.monotonic_ms, ahead.utc_s, store)
    assert history.clock_doubted and history.used("P", True) == {7, 8} and not history.blocked()
    near = Clock(t + 3600)
    trusted = HalfHistory(near.monotonic_ms, near.utc_s, store)
    assert not trusted.clock_doubted and trusted.used("P", True) == {7, 8}
    near.mono = 23 * 3600 * 1000 + 1
    assert trusted.used("P", True) == set()  # 8 aged out an hour earlier, 7 now too
    store.close()
