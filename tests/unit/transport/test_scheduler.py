# SPDX-License-Identifier: AGPL-3.0-or-later
"""The transmit queue's scheduler: spec 7.9, decision 0044 (T4.8)."""

import pytest

from pyrsos.codec import Frame, SessionHeader
from pyrsos.codec.frames import LinkProbe
from pyrsos.codec.registry import FrameType
from pyrsos.transport.scheduler import Lane, Quality, Queued, TxQueue

PROBE = Frame(SessionHeader(FrameType.LINK_PROBE, 1, 0, False, True), LinkProbe(1, 0, 0))


def entry(
    name: str,
    lane: Lane,
    flow: tuple[int | None, int] = (1, -1),
    size: int = 100,
    resend: bool = False,
) -> Queued:
    data = name.encode().ljust(size, b".")
    return Queued(PROBE, data, 1, lane, flow, resend=resend)


def drain(q: TxQueue, n: int | None = None) -> list[str]:
    out = []
    while len(q) and (n is None or len(out) < n):
        index = q.choose(lambda e: True)
        if index is None:  # what is left is paused
            break
        out.append(q.take(index).data.split(b".")[0].decode())
    return out


def test_lanes_are_served_in_order_and_fifo_within_control() -> None:
    q = TxQueue()
    for e in (
        entry("bulk", Lane.BULK, (1, 3)),
        entry("normal", Lane.NORMAL, (1, 2)),
        entry("ctl1", Lane.CONTROL),
        entry("interactive", Lane.INTERACTIVE, (1, 1)),
        entry("resend", Lane.INTERACTIVE, (1, 1), resend=True),  # its channel's class
        entry("ctl2", Lane.CONTROL),
    ):
        q.push(e)
    assert drain(q) == ["ctl1", "ctl2", "resend", "interactive", "normal", "bulk"]


def test_every_retransmission_overtakes_new_data_of_its_class() -> None:
    # Decisions 0044, 0077: with new data of the same class always waiting, each
    # retransmission goes out at the next opportunity, not only the first one.
    q = TxQueue()
    for i in range(20):
        q.push(entry(f"new{i}", Lane.INTERACTIVE, (1, 1)))
    sent = drain(q, 3)
    for k in range(3):
        q.push(entry(f"re{k}", Lane.INTERACTIVE, (1, 1), resend=True))
    q.push(entry("new-late", Lane.INTERACTIVE, (1, 1)))
    assert drain(q, 3) == ["re0", "re1", "re2"] and sent == ["new0", "new1", "new2"]


def test_flows_of_one_class_share_by_airtime_not_by_frames() -> None:
    # Two applications in the same class: one sends 240-byte frames, the other
    # 60-byte ones. Deficit round robin gives them about equal bytes on the air.
    q = TxQueue(quantum=256)
    for i in range(40):
        q.push(entry(f"big{i}", Lane.NORMAL, (1, 1), size=240))
    for i in range(160):
        q.push(entry(f"small{i}", Lane.NORMAL, (1, 2), size=60))
    sent = drain(q, 60)
    big = 240 * sum(1 for s in sent if s.startswith("big"))
    small = 60 * sum(1 for s in sent if s.startswith("small"))
    assert abs(big - small) <= 256  # within one quantum
    assert any(s.startswith("small") for s in sent[:3]) and any(
        s.startswith("big") for s in sent[:3]
    )


def test_degraded_quality_pauses_bulk_then_normal() -> None:
    q = TxQueue()
    for e in (entry("bulk", Lane.BULK, (1, 3)), entry("normal", Lane.NORMAL, (1, 2))):
        q.push(e)
    q.quality = Quality.POOR
    assert q.choose(lambda e: True) is None  # both paused
    q.push(entry("interactive", Lane.INTERACTIVE, (1, 1)))
    q.push(entry("ctl", Lane.CONTROL))
    assert drain(q) == ["ctl", "interactive"]  # control and interactive stay eligible
    q.quality = Quality.FAIR
    assert drain(q) == ["normal"]
    q.quality = Quality.GOOD
    assert drain(q) == ["bulk"]


def test_frames_not_yet_allowed_wait_and_removal_keeps_the_rotation_right() -> None:
    q = TxQueue()
    q.push(entry("held", Lane.CONTROL))
    q.push(entry("data", Lane.NORMAL, (1, 2)))
    q.push(entry("other", Lane.NORMAL, (2, 2)))
    first = q.choose(lambda e: False)
    assert first is None
    q.remove_where(lambda e: e.flow == (1, 2))
    assert drain(q) == ["held", "other"]
    q.push(entry("again", Lane.NORMAL, (1, 2)))
    q.clear()
    assert len(q) == 0 and q.choose(lambda e: True) is None
    with pytest.raises(ValueError):
        TxQueue(quantum=0)


# ------------------------------------------------------- decision 0077


def _bytes_served(q: TxQueue, picks: int) -> dict[tuple[int | None, int], int]:
    served: dict[tuple[int | None, int], int] = {}
    for _ in range(picks):
        index = q.choose(lambda e: True)
        assert index is not None
        e = q.take(index)
        served[e.flow] = served.get(e.flow, 0) + len(e.data)
    return served


def test_frames_larger_than_the_quantum_wait_their_fair_rounds() -> None:
    # Finding 7: a 600-byte flow and a 60-byte flow, quantum 256, both always
    # backlogged, share airtime by bytes: the large one is not served whenever it
    # happens to be first in rotation.
    q = TxQueue(quantum=256)
    for _ in range(200):
        q.push(entry("big", Lane.NORMAL, (1, 1), size=600))
        q.push(entry("small", Lane.NORMAL, (1, 2), size=60))
    served = _bytes_served(q, 150)
    big, small = served[(1, 1)], served[(1, 2)]
    assert abs(big - small) <= 600 + 60  # within one frame of each other
    assert big > 0 and small > 0  # both progress


def test_a_lone_large_frame_is_still_sent() -> None:
    q = TxQueue(quantum=64)
    q.push(entry("huge", Lane.BULK, (1, 1), size=1_000))
    index = q.choose(lambda e: True)
    assert index is not None and q.take(index).flow == (1, 1) and len(q) == 0


def test_a_bulk_retransmission_never_delays_interactive_data() -> None:
    # Finding 79, decision 0077: retransmissions stay in their channel's class.
    q = TxQueue()
    for k in range(5):
        q.push(entry(f"bulk-re{k}", Lane.BULK, (1, 3), resend=True))
    q.push(entry("chat", Lane.INTERACTIVE, (1, 1)))
    q.push(entry("chat-re", Lane.INTERACTIVE, (1, 1), resend=True))
    assert drain(q, 2) == ["chat-re", "chat"]  # interactive first, its retry first


def test_oversized_retransmissions_share_fairly_too() -> None:
    # The reviewer's check: deficit round robin holds for retransmissions as well
    # as new data, frames larger than the quantum included.
    q = TxQueue(quantum=256)
    for _ in range(200):
        q.push(entry("big-re", Lane.NORMAL, (1, 1), size=600, resend=True))
        q.push(entry("small-re", Lane.NORMAL, (1, 2), size=60, resend=True))
    served = _bytes_served(q, 150)
    assert abs(served[(1, 1)] - served[(1, 2)]) <= 600 + 60


def test_all_five_quality_classes() -> None:
    # Finding 39, spec 11.6: good all; fair no bulk; poor interactive and control;
    # very poor control and small single-frame records; lost control only. Each
    # change takes effect at once, both ways.
    from pyrsos.codec.frames import Datagram, RecordFragment, RecordSingle

    header = SessionHeader(FrameType.RECORD_SINGLE, 1, 0, False, False)

    def data(name: str, lane: Lane, body: object) -> Queued:
        return Queued(Frame(header, body), name.encode(), 1, lane, (1, int(lane)))  # type: ignore[arg-type]

    def eligible(q: TxQueue) -> set[str]:
        return {e.data.decode() for e in q._entries if q._quality_allows(e)}

    q = TxQueue(very_poor_limit=10)
    for e in (
        Queued(PROBE, b"ctl", 1),
        data("chat", Lane.INTERACTIVE, RecordSingle(1, 0, b"hi")),
        data("mail", Lane.NORMAL, RecordSingle(2, 0, b"short")),
        data("file", Lane.BULK, RecordFragment(3, 0, 0, 2, b"x" * 50)),
        data("long", Lane.INTERACTIVE, RecordSingle(1, 1, b"y" * 50)),
        data("dgram", Lane.INTERACTIVE, Datagram(1, b"d")),
    ):
        q.push(e)
    expected = {
        Quality.GOOD: {"ctl", "chat", "mail", "file", "long", "dgram"},
        Quality.FAIR: {"ctl", "chat", "mail", "long", "dgram"},
        Quality.POOR: {"ctl", "chat", "long", "dgram"},
        Quality.VERY_POOR: {"ctl", "chat", "mail"},
        Quality.LOST: {"ctl"},
    }
    for quality in (*Quality, Quality.GOOD):  # down through every class, and back
        q.quality = quality
        assert eligible(q) == expected[quality], quality
    q.quality = Quality.LOST
    first = q.choose(lambda e: True)
    assert first is not None and q.take(first).data == b"ctl"
    assert q.choose(lambda e: True) is None  # nothing else goes while lost
