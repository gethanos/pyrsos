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
from pyrsos.gateway.store import Store, StoreError, StoreFailed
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


@pytest.mark.skipif(os.name != "posix", reason="the permissions of POSIX")
@pytest.mark.parametrize(("before", "after"), [(None, 0o600), (0o644, 0o640), (0o660, 0o660)])
def test_the_store_is_closed_to_other_users(tmp_path: Path, before: int | None, after: int) -> None:
    path = tmp_path / "gw.sqlite3"
    if before is not None:
        path.touch()
        path.chmod(before)
    with Store(path) as store:
        store.commit_if_new(PEER, MESSAGE, None)
        for name in ("gw.sqlite3", "gw.sqlite3-wal", "gw.sqlite3-shm"):
            assert (tmp_path / name).stat().st_mode & 0o777 == after, name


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
    done = child("halves", str(path), "QD1ABC", "777")  # every half but 777, then exit
    assert done.returncode == 0, done.stderr
    clock = Clock()
    with Store(path) as store:
        history = HalfHistory(clock.monotonic_ms, clock.utc_s, store)
    used = history.used("QD1ABC", True)
    assert len(used) == 0xFFFE and 777 not in used
    assert history.used("QD1ABC", False) == set() and history.used("SV9XXX", True) == set()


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
    # Decision 0093: what the API and the outbox use fails as StoreFailed, naming
    # the operation, never as a bare database error.
    with pytest.raises(StoreFailed, match="client_by_token"):
        store.client_by_token("x")
    with pytest.raises(StoreFailed, match="outbox_page"):
        store.outbox_page(None, 10)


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


# ----------------- restart-conservative monotonic quarantine (decision 0053)

HOUR, DAY_S = 3600, 24 * 3600


def loaded(store: Store, utc: int | None) -> tuple[HalfHistory, Clock]:
    clock = Clock(utc)
    return HalfHistory(clock.monotonic_ms, clock.utc_s, store), clock


def test_a_half_used_just_before_a_restart_with_the_clock_far_ahead(tmp_path: Path) -> None:
    # The exact case: used 30 minutes before the restart, and the clock now 23 h
    # fast. The stored time would make it look 23.5 h old; it is not consulted.
    store = Store(tmp_path / "gw.sqlite3")
    t = 1_800_000_000
    store.save_half(UsedHalf("P", True, 7, t - HOUR // 2))
    history, clock = loaded(store, t + 23 * HOUR)
    for hours in (0, 1, 12, 23):
        clock.mono = hours * HOUR * 1000
        assert history.used("P", True) == {7}, hours
    clock.mono = DAY_S * 1000 - 1
    assert history.used("P", True) == {7}  # a full day of running time
    clock.mono = DAY_S * 1000
    assert history.used("P", True) == set()
    assert store.load_halves(None) == []  # released, and gone from the store
    store.close()


@pytest.mark.parametrize("stored", [1, 1_800_000_000, 4_000_000_000, None])
@pytest.mark.parametrize(
    "now", [1_800_000_000 - 30 * DAY_S, 1_800_000_000, 1_800_000_000 + 30 * DAY_S, None]
)
def test_stored_times_and_the_clock_decide_nothing(
    tmp_path: Path, stored: int | None, now: int | None
) -> None:
    store = Store(tmp_path / "gw.sqlite3")
    store.save_half(UsedHalf("P", False, 9, stored))
    history, clock = loaded(store, now)
    clock.mono = DAY_S * 1000 - 1
    assert history.used("P", False) == {9}  # every combination: a full day from the load
    clock.mono = DAY_S * 1000
    assert history.used("P", False) == set()
    store.close()


def test_the_clock_jumping_while_running_changes_no_deadline(tmp_path: Path) -> None:
    store = Store(tmp_path / "gw.sqlite3")
    history, clock = loaded(store, 1_800_000_000)
    history.record("P", True, 3)
    for jump in (+10 * DAY_S, -10 * DAY_S, +1, None):
        clock.utc = None if jump is None else 1_800_000_000 + jump
        clock.mono += HOUR * 1000
        assert history.used("P", True) == {3}
    clock.mono = DAY_S * 1000
    assert history.used("P", True) == set()
    store.close()


def test_repeated_restarts_reset_the_horizon_and_never_shorten_it(tmp_path: Path) -> None:
    path = tmp_path / "gw.sqlite3"
    with Store(path) as store:
        history, clock = loaded(store, 1_800_000_000)
        history.record("P", True, 5)
        clock.mono = 23 * HOUR * 1000  # stopped an hour before release
    for _ in range(3):  # three more starts, each stopped 23 h in
        with Store(path) as store:
            history, clock = loaded(store, None)
            clock.mono = 23 * HOUR * 1000
            assert history.used("P", True) == {5}
    with Store(path) as store:  # finally a full day of running time
        history, clock = loaded(store, None)
        clock.mono = DAY_S * 1000
        assert history.used("P", True) == set()
    with Store(path) as store:
        assert store.load_halves(None) == []


def test_a_store_that_cannot_delete_keeps_the_half_reserved(tmp_path: Path) -> None:
    from pyrsos.transport.halves import StoreUnavailable

    class NoDelete:
        def __init__(self) -> None:
            self.rows = [UsedHalf("P", True, 1, None)]

        def load_halves(self, since_utc_s: int | None) -> list[UsedHalf]:
            return list(self.rows)

        def save_half(self, used: UsedHalf) -> None:
            self.rows.append(used)

        def delete_half(self, used: UsedHalf) -> None:
            raise StoreUnavailable("read-only")

    store = NoDelete()
    clock = Clock(None)
    history = HalfHistory(clock.monotonic_ms, clock.utc_s, store)
    clock.mono = DAY_S * 1000
    assert history.used("P", True) == set() and store.rows  # free here, still stored
    again = HalfHistory(clock.monotonic_ms, clock.utc_s, store)
    assert again.used("P", True) == {1}  # the next start reserves it again


def test_an_idempotent_submission_that_fails_stores_nothing(tmp_path: Path) -> None:
    from pyrsos.transport.halves import StoreUnavailable

    store = Store(tmp_path / "gw.sqlite3")
    with pytest.raises(StoreFailed, match="outbox_add_once"):  # no such client
        store.outbox_add_once(99, "k", "P", MESSAGE, None)
    assert store.outbox_all() == []
    store.close()
    with pytest.raises(StoreUnavailable):
        store.delete_half(UsedHalf("P", True, 1, None))


def test_many_threads_share_one_store_safely(tmp_path: Path) -> None:
    # The API's WebSocket handlers and the runtime may call the store from
    # different threads; its lock keeps each call, and each transaction, whole.
    import threading

    from pyrsos.apps.im import Message as M

    store = Store(tmp_path / "gw.sqlite3")
    store.client_add("c", "user", "h" * 64, None)
    errors: list[BaseException] = []

    def work(n: int) -> None:
        try:
            for i in range(400):
                store.client_by_token("h" * 64)
                store.commit_if_new(f"P{n}", M(n * 1000 + i, 0, "x"), None)
                store.inbox(f"P{n}")
                store.save_half(UsedHalf(f"P{n}", True, i + 1, None))
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(store.inbox()) == 12 * 400 and len(store.load_halves(None)) == 12 * 400
    store.close()


def test_the_working_frequency_is_kept(tmp_path: Path) -> None:
    # Decision 0119: the operator's last choice, whatever it is, over a restart.
    with Store(tmp_path / "s.sqlite3") as store:
        assert store.working_frequency() == (None, None)
        store.set_working_frequency(14_100_000, "PKTUSB")
        store.set_working_frequency(5_351_500, None)
    with Store(tmp_path / "s.sqlite3") as store:
        assert store.working_frequency() == (5_351_500, None)
        store.set_working_frequency(5_351_500, "USB")
        assert store.working_frequency() == (5_351_500, "USB")


def test_the_narrow_signal_is_kept_over_the_update_that_renamed_it(tmp_path: Path) -> None:
    # Decision 0137: what the operator chose before the update still holds after it.
    path = tmp_path / "s.sqlite3"
    earlier = {number: step for number, step in MIGRATIONS.items() if number < 8}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("pyrsos.gateway.store.sqlite.MIGRATIONS", earlier)
        Store(path).close()
    with sqlite3.connect(path) as db:
        db.execute(
            "INSERT INTO working_frequency (only, dial_hz, mode, robust_only)"
            " VALUES (1, 10129500, 'USB', 1)"
        )
    db.close()
    with Store(path) as store:
        assert store.working_frequency() == (10_129_500, "USB") and store.narrow_only()


def test_a_pause_is_kept(tmp_path: Path) -> None:
    # Decision 0130: a restart does not end it.
    for paused in (True, True, False):
        with Store(tmp_path / "s.sqlite3") as store:
            store.set_paused(paused)
        with Store(tmp_path / "s.sqlite3") as store:
            assert store.paused() is paused


def test_the_sound_levels_are_kept(tmp_path: Path) -> None:
    # Decision 0132.
    with Store(tmp_path / "s.sqlite3") as store:
        assert store.levels() == (None, None)
        store.set_levels(None, 50)
        assert store.levels() == (None, 50)
        store.set_levels(35, 60)
    with Store(tmp_path / "s.sqlite3") as store:
        assert store.levels() == (35, 60)


def test_where_the_sound_card_is_now_is_kept_for_the_place_it_was_at(tmp_path: Path) -> None:
    # Decision 0141: a station file with another card starts from its own place again.
    with Store(tmp_path / "s.sqlite3") as store:
        assert store.card_place("usb-1-2.2") is None
        store.set_card_place("usb-1-2.2", "usb-1-3")
        store.set_card_place("usb-1-2.2", "usb-1-4")
    with Store(tmp_path / "s.sqlite3") as store:
        assert store.card_place("usb-1-2.2") == "usb-1-4"
        assert store.card_place("usb-1-1") is None
