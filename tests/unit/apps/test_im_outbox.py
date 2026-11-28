# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pyrsos-IM sending: states, retry by UID, expiry and the order of events (spec
10.4; decision 0051; T5.3)."""

import random
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from pyrsos.apps.im import decode_record
from pyrsos.apps.im.outbox import EXPIRED, PEER_LIMIT, Outbox, State
from pyrsos.codec import ProfileRef
from pyrsos.gateway.store import Store
from pyrsos.transport.runtime import ChannelLink, RecordResult

PEER = "DL1ABC"
DAY = 24 * 3600 * 1000


class Clock:
    def __init__(self, utc: int | None = 1_800_000_000) -> None:
        self.mono, self._utc = 0, utc

    def monotonic_ms(self) -> int:
        return self.mono

    def utc_s(self) -> int | None:
        return None if self._utc is None else self._utc + self.mono // 1000


@dataclass
class FakeLink:
    open: bool = True
    peer_params: tuple[tuple[int, bytes], ...] = ()
    sent: list[tuple[int, bytes, int]] = field(default_factory=list)  # record id, bytes, expiry

    def channel_to(self, peer: str) -> ChannelLink | None:
        if not self.open:
            return None
        return ChannelLink(7, peer, 1, ProfileRef(1, 1), self.peer_params)

    def send(self, link: ChannelLink, record: bytes, expires_in_ms: int) -> int | None:
        self.sent.append((len(self.sent), record, expires_in_ms))
        return len(self.sent) - 1


def setup(tmp_path: Path, utc: int | None = 1_800_000_000, open_link: bool = True):  # type: ignore[no-untyped-def]
    store = Store(tmp_path / "a.sqlite3")
    clock, link = Clock(utc), FakeLink(open_link)
    outbox = Outbox(store, link, clock.monotonic_ms, clock.utc_s, random.Random(1).getrandbits)
    return store, clock, link, outbox


def state(store: Store) -> tuple[State, str | None]:
    entry = store.outbox_all()[-1]
    return entry.state, entry.reason


def done(outbox: Outbox, record_id: int, outcome: str, reason: int | None = None) -> None:
    outbox.result(RecordResult(7, 1, record_id, outcome, reason))


def test_the_uid_is_stored_before_anything_is_sent(tmp_path: Path) -> None:
    store, clock, link, outbox = setup(tmp_path, open_link=False)
    uid = outbox.submit(PEER, "ΓΕΙΑ 73")
    entry = store.outbox_all()[0]
    assert (entry.state, entry.message.uid, entry.message.text) == (State.QUEUED, uid, "ΓΕΙΑ 73")
    assert entry.expires_utc_s == 1_800_000_000 + DAY // 1000
    assert link.sent == []  # no channel yet: nothing sent
    link.open = True
    outbox.pump()
    assert state(store) == (State.SENDING, None)  # handed to the transport, not delivered
    assert decode_record(link.sent[0][1]).uid == uid
    done(outbox, 0, "accepted")
    assert state(store) == (State.DELIVERED, None)
    store.close()


def test_outcomes_and_retries_keep_the_uid(tmp_path: Path) -> None:
    store, clock, link, outbox = setup(tmp_path)
    uid = outbox.submit(PEER, "retry me")
    done(outbox, 0, "rejected", 0x93)  # retryable: Pending retry, after a wait
    assert state(store) == (State.PENDING_RETRY, None)
    outbox.pump()
    assert len(link.sent) == 1  # not yet
    clock.mono += 30_000
    outbox.pump()
    done(outbox, 1, "delivery_unknown")
    clock.mono += 60_000  # the wait doubled
    outbox.pump()
    done(outbox, 2, "not_sent")
    clock.mono += 120_000
    outbox.pump()
    done(outbox, 3, "accepted")
    assert {decode_record(r).uid for _, r, _ in link.sent} == {uid}  # one UID, four sends
    assert state(store) == (State.DELIVERED, None)
    done(outbox, 3, "accepted")  # a result for nothing in flight changes nothing
    store.close()


def test_a_final_rejection_or_the_peers_limit_fails_the_message(tmp_path: Path) -> None:
    store, clock, link, outbox = setup(tmp_path)
    outbox.submit(PEER, "x")
    done(outbox, 0, "rejected", 0x12)
    assert state(store) == (State.FAILED, "0x12")
    link.peer_params = ((0x10, b"\x00\x05"),)  # the peer takes 5 bytes at most
    outbox.submit(PEER, "123456")
    assert state(store) == (State.FAILED, PEER_LIMIT) and len(link.sent) == 1
    store.close()


def test_expiry(tmp_path: Path) -> None:
    store, clock, link, outbox = setup(tmp_path, open_link=False)
    outbox.submit(PEER, "never sent")
    clock.mono += DAY
    outbox.pump()
    assert state(store) == (State.FAILED, EXPIRED)
    link.open = True
    outbox.submit(PEER, "cancelled in flight")
    assert link.sent[-1][2] == DAY  # the transport is told when it expires
    clock.mono += DAY
    done(outbox, 0, "rejected", 0x05)  # the transport cancelled it at expiry
    assert state(store) == (State.FAILED, EXPIRED)
    outbox.submit(PEER, "unknown at expiry")
    clock.mono += DAY
    done(outbox, 1, "delivery_unknown")
    assert state(store) == (State.FAILED, EXPIRED)
    store.close()


# ------------------------------------- the order of events (decision 0051)


def test_accepted_against_expiry_in_both_orders(tmp_path: Path) -> None:
    store, clock, link, outbox = setup(tmp_path)
    outbox.submit(PEER, "late answer")
    clock.mono += DAY
    store.outbox_move(1, State.FAILED, (State.SENDING,), reason=EXPIRED)  # expiry first
    done(outbox, 0, "accepted")  # then the late ACCEPTED: it was delivered
    assert state(store) == (State.DELIVERED, None)
    outbox.pump()  # expiry again later changes nothing
    assert state(store) == (State.DELIVERED, None)
    store.close()


def test_rejected_against_expiry_in_both_orders(tmp_path: Path) -> None:
    open_states = (State.QUEUED, State.SENDING, State.PENDING_RETRY)
    for first in ("rejected", "expiry"):
        (tmp_path / first).mkdir()
        store, clock, link, outbox = setup(tmp_path / first)
        outbox.submit(PEER, "no")
        clock.mono += DAY
        if first == "rejected":
            done(outbox, 0, "rejected", 0x12)
            store.outbox_move(1, State.FAILED, open_states, reason=EXPIRED)
        else:
            store.outbox_move(1, State.FAILED, open_states, reason=EXPIRED)
            done(outbox, 0, "rejected", 0x12)
        assert state(store)[0] is State.FAILED  # Failed either way; the first cause is kept
        store.close()


def test_accepted_against_restart_recovery_in_both_orders(tmp_path: Path) -> None:
    store, clock, link, outbox = setup(tmp_path)
    outbox.submit(PEER, "a")
    done(outbox, 0, "accepted")
    assert store.outbox_recover() == 0  # Delivered: recovery leaves it alone
    assert state(store) == (State.DELIVERED, None)
    outbox.submit(PEER, "b")
    assert store.outbox_recover() == 1  # in flight at the restart: Pending retry
    assert store.outbox_move(2, State.DELIVERED, (State.QUEUED, State.SENDING, State.PENDING_RETRY))
    assert state(store) == (State.DELIVERED, None)
    store.close()


# ----------------------------------------------------------------- restart


@pytest.mark.parametrize("utc", [1_800_000_000, None])
def test_recovery_after_a_restart(tmp_path: Path, utc: int | None) -> None:
    store, clock, link, outbox = setup(tmp_path, utc=utc, open_link=False)
    uid = outbox.submit(PEER, "survives")
    store.close()
    store = Store(tmp_path / "a.sqlite3")  # a new gateway, a fresh monotonic clock
    clock2, link2 = Clock(None if utc is None else utc + 3600), FakeLink(True)
    again = Outbox(store, link2, clock2.monotonic_ms, clock2.utc_s)
    assert again.recover() == 1
    assert state(store) == (State.PENDING_RETRY, None)
    again.pump()
    assert decode_record(link2.sent[0][1]).uid == uid  # the same UID
    left = link2.sent[0][2]
    assert left == (DAY - 3600_000 if utc is not None else DAY)  # what is left, or a full day
    again.session_ended(7)
    assert state(store) == (State.PENDING_RETRY, None)
    store.close()


def test_a_send_the_transport_refuses_stays_queued(tmp_path: Path) -> None:
    store, clock, link, outbox = setup(tmp_path)
    link.send = lambda link_, record, expires: None  # type: ignore[method-assign,assignment]
    outbox.submit(PEER, "later")
    assert state(store) == (State.QUEUED, None)
    store.close()


def test_a_record_cut_off_by_its_channel_closing_is_retried(tmp_path: Path) -> None:
    # Spec 10.4 (revision 11): REJECTED 0x03 means the channel closed under the
    # record; the receiving application never judged the message (decision 0064).
    store, clock, link, outbox = setup(tmp_path)
    uid = outbox.submit(PEER, "cut off")
    done(outbox, 0, "rejected", 0x03)
    assert state(store) == (State.PENDING_RETRY, None)
    clock.mono += 30_000
    outbox.pump()
    assert decode_record(link.sent[-1][1]).uid == uid  # sent again, same UID
    done(outbox, 1, "rejected", 0x02)  # a real refusal still fails it
    assert state(store) == (State.FAILED, "0x02")
    store.close()
