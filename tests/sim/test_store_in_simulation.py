# SPDX-License-Identifier: AGPL-3.0-or-later
"""The store under two running stations: sessions without a half history (spec
4.2), and the Pyrsos-IM inbox through the transport (M04, M05; T5.2)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from pyrsos.apps.im import Inbox, InboxUnavailable, Message, encode_message
from pyrsos.gateway.store import Store
from pyrsos.sim import Simulation
from pyrsos.state import Outcome, Phase, RecordDone
from pyrsos.transport.halves import StoreUnavailable, UsedHalf
from pyrsos.transport.runtime import SessionsUnavailable
from tests.sim.test_runtime_in_simulation import IM, A, B, cfg, connected
from tests.sim_runtime import runtime_station
from tests.store_child import MESSAGE

ROOT = Path(__file__).resolve().parents[2]
DAY_MS = 24 * 3600 * 1000


class Unreadable:
    """A half store that cannot be read or written."""

    def load_halves(self, since_utc_s: int | None) -> list[UsedHalf]:
        raise StoreUnavailable("disk I/O error")

    def save_half(self, used: UsedHalf) -> None:
        raise StoreUnavailable("disk I/O error")

    def delete_half(self, used: UsedHalf) -> None:
        raise StoreUnavailable("disk I/O error")


class WriteOnlyFails(Unreadable):
    def load_halves(self, since_utc_s: int | None) -> list[UsedHalf]:
        return []


def stations(seed: int, store_a: object = None, store_b: object = None):  # type: ignore[no-untyped-def]
    sim = Simulation(seed)
    a = runtime_station(sim, cfg(A), half_store=store_a)  # type: ignore[arg-type]
    b = runtime_station(sim, cfg(B), half_store=store_b)  # type: ignore[arg-type]
    a.runtime.start()
    b.runtime.start()
    sim.run(until_ms=130_000)
    return sim, a, b


def test_without_a_half_history_no_session_is_opened_or_accepted() -> None:
    sim, a, b = stations(61, store_a=Unreadable(), store_b=Unreadable())
    with pytest.raises(SessionsUnavailable) as caught:
        a.runtime.connect(B, (IM.app,))
    assert 0 < caught.value.retry_after_s <= 24 * 3600
    # B cannot open its history either: a request from a third, healthy station
    # gets SESSION_REJECT busy with a retry-after, never silence (6.5).
    c = runtime_station(sim, cfg("QK1A"))
    c.runtime.start()
    sim.run(until_ms=sim.now_ms + 130_000)
    key = c.runtime.connect(B, (IM.app,))
    sim.run(until_ms=sim.now_ms + 60_000)
    assert c.runtime.sessions[key].state.phase is Phase.CLOSED
    assert any(n.kind == "rejected" and n.reason == 1 for _, _, n in c.runtime.notes)
    # Once the horizon has passed since start-up, sessions are possible again.
    sim.run(until_ms=sim.now_ms + DAY_MS)
    assert connected(sim, a, b) is not None


def test_a_half_that_cannot_be_written_is_never_used() -> None:
    sim, a, b = stations(62, store_a=WriteOnlyFails(), store_b=WriteOnlyFails())
    with pytest.raises(SessionsUnavailable):
        a.runtime.connect(B, (IM.app,))
    c = runtime_station(sim, cfg("QK1A"))
    c.runtime.start()
    sim.run(until_ms=sim.now_ms + 130_000)
    key = c.runtime.connect(B, (IM.app,))
    sim.run(until_ms=sim.now_ms + 60_000)
    assert c.runtime.sessions[key].state.phase is Phase.CLOSED  # B declined: busy


def test_a_runtime_avoids_the_halves_a_previous_process_used(tmp_path: Path) -> None:
    path = tmp_path / "a.sqlite3"
    Store(path).close()
    env = {**os.environ, "PYTHONPATH": f"{ROOT / 'src'}{os.pathsep}{ROOT}"}
    done = subprocess.run(
        [sys.executable, "-m", "tests.store_child", "halves", str(path), B, "777"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    with Store(path) as store:
        sim, a, b = stations(63, store_a=store)
        key = connected(sim, a, b)
        assert (a.runtime.sessions[key].session_id or 0) >> 16 == 777  # the only half left


# ------------------------------------------------- Pyrsos-IM through the air


class BrokenInbox:
    def commit_if_new(self, peer: str, message: Message, arrived_utc_s: int | None) -> bool:
        raise InboxUnavailable("disk I/O error")


@pytest.mark.conformance("M04")
def test_M04_inbox_commit_failure_is_rejected_0x93_and_never_accepted() -> None:
    sim, a, b = stations(64)
    key = connected(sim, a, b)
    b.runtime.register_application(IM.app, Inbox(BrokenInbox()).on_record)
    a.runtime.send_record(key, 1, encode_message(MESSAGE))
    sim.run(until_ms=sim.now_ms + 120_000)
    done = [r for _, _, r in a.runtime.record_results if isinstance(r, RecordDone)]
    assert done == [RecordDone(1, 0, Outcome.REJECTED, 0x93)]


@pytest.mark.conformance("M05")
def test_M05_crash_after_commit_before_ack_retry_is_a_duplicate_shown_once(tmp_path: Path) -> None:
    path = tmp_path / "b.sqlite3"
    Store(path).close()
    env = {**os.environ, "PYTHONPATH": f"{ROOT / 'src'}{os.pathsep}{ROOT}"}
    # B's gateway commits the message, then dies before its ACK can go out.
    crashed = subprocess.run(
        [sys.executable, "-m", "tests.store_child", "crash", str(path), "after_commit", A],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert crashed.returncode == 9, crashed.stderr
    # B restarts on the same store; A, never told, sends the message again
    # with the same UID in a new session.
    sim, a, b = stations(65)
    store = Store(path)
    inbox = Inbox(store)
    b.runtime.register_application(IM.app, inbox.on_record)
    key = connected(sim, a, b)
    a.runtime.send_record(key, 1, encode_message(MESSAGE))
    sim.run(until_ms=sim.now_ms + 120_000)
    done = [r for _, _, r in a.runtime.record_results if isinstance(r, RecordDone)]
    assert done == [RecordDone(1, 0, Outcome.ACCEPTED)]  # the retry is accepted
    assert [o.outcome for o in inbox.log] == ["duplicate"]
    assert len(store.inbox()) == 1  # and the message is there once
    store.close()
