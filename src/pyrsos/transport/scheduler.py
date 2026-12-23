# SPDX-License-Identifier: AGPL-3.0-or-later
"""The station's transmit queue and its scheduler (spec 7.9; T4.8).

Every frame waiting for the channel sits in one of four lanes, served in
strict order: control (session, ACK, probe, recovery, discovery), then the
priority class of its channel's application: interactive, normal, bulk. A
retransmission stays in its channel's class and goes before new data there,
so a lost fragment of a chat message still beats new chat messages, while a
bulk transfer's retransmissions can never delay interactive traffic; the
retry limits bound how much retransmission any record makes (decision 0077).
Each lane is first in, first out per flow, so frames that depend on each
other keep their order. Within a data class the flows (one per session and
channel) share the channel by deficit round robin weighted by airtime, so
one busy application cannot shut another out; a single mode for now makes
airtime proportional to bytes. When link quality degrades, bulk pauses
first, then normal; control and interactive traffic stay eligible (spec 7.9,
11.6).
"""

from __future__ import annotations

import enum
from collections.abc import Callable, Iterator
from typing import NamedTuple

from pyrsos.codec import Frame
from pyrsos.codec.frames import RecordSingle


class Lane(enum.IntEnum):
    CONTROL = 0
    INTERACTIVE = 1
    NORMAL = 2
    BULK = 3


class Quality(enum.Enum):
    """Link quality as the link profile reports it, the five classes of spec 11.6,
    with the values an adapter's Metrics uses."""

    GOOD = "good"  # every class
    FAIR = "fair"  # bulk pauses
    POOR = "poor"  # interactive and control only
    VERY_POOR = "very_poor"  # control, and records that fit one frame under a size limit
    LOST = "lost"  # control only; the runtime starts recovery (8.3)


# Very poor: a record goes only if it fits one frame of at most this many bytes of
# application data (local policy, spec 11.6; decision 0077).
VERY_POOR_RECORD_LIMIT = 128

PAUSED = {
    Quality.GOOD: frozenset(),
    Quality.FAIR: frozenset({Lane.BULK}),
    Quality.POOR: frozenset({Lane.BULK, Lane.NORMAL}),
    Quality.VERY_POOR: frozenset(),  # by frame, below
    Quality.LOST: frozenset({Lane.INTERACTIVE, Lane.NORMAL, Lane.BULK}),
}

Flow = tuple[int | None, int]  # (session key, channel); control frames use channel -1


class Queued(NamedTuple):
    frame: Frame
    data: bytes
    key: int | None  # the owning session's runtime key
    lane: Lane = Lane.CONTROL
    flow: Flow = (None, -1)
    robust: bool = True  # False: data, sent in the link's current data mode
    not_after_ms: int | None = None  # never sent at or after this time
    resend: bool = False  # a retransmission: first within its class


class TxQueue:
    """Frames waiting for the channel, and the choice of the next one.

    It also remembers the frames of the burst handed to the radio until its end: a
    burst that was not keyed after all comes back (``put_back``), without what was
    withdrawn meanwhile (decision 0122)."""

    def __init__(self, quantum: int = 256, very_poor_limit: int = VERY_POOR_RECORD_LIMIT) -> None:
        if quantum <= 0:
            raise ValueError("the round-robin quantum must be positive")
        self.quantum = quantum  # at least one full frame per visit
        self.very_poor_limit = very_poor_limit
        self.quality = Quality.GOOD
        self._entries: list[Queued] = []
        self._handed: list[Queued] = []  # with the radio, in the order they were taken
        self._deficit: dict[Flow, int] = {}
        self._rotation: dict[Lane, list[Flow]] = {}  # active flows in visiting order

    # ------------------------------------------------------- list behaviour

    def __len__(self) -> int:
        return len(self._entries)

    def __iter__(self) -> Iterator[Queued]:
        return iter(self._entries)

    def __getitem__(self, index: int) -> Queued:
        return self._entries[index]

    def clear(self) -> None:
        self._entries.clear()
        self._handed.clear()
        self._deficit.clear()
        self._rotation.clear()

    def push(self, entry: Queued) -> None:
        self._entries.append(entry)
        rotation = self._rotation.setdefault(entry.lane, [])
        if entry.flow not in rotation:
            rotation.append(entry.flow)

    def edit(self, change: Callable[[Queued], Queued | None]) -> None:
        """Every entry becomes what ``change`` makes of it; None takes it out. So do
        those with the radio, for the case that they come back."""
        self._entries = [new for e in self._entries if (new := change(e)) is not None]
        self._handed = [new for e in self._handed if (new := change(e)) is not None]
        self._forget_idle()

    def remove_where(self, drop: Callable[[Queued], bool]) -> None:
        self.edit(lambda e: None if drop(e) else e)

    def hand_over(self, entries: list[Queued]) -> None:
        """``entries``, already taken, are with the radio."""
        self._handed = list(entries)

    def put_back(self) -> None:
        """The burst with the radio was not keyed: its frames come first again, and
        their flows get back what they were charged."""
        back, self._handed = self._handed, []
        waiting, self._entries = self._entries, []
        for entry in (*back, *waiting):
            self.push(entry)
        for entry in back:
            self._deficit[entry.flow] = self._deficit.get(entry.flow, 0) + len(entry.data)

    def saved(self) -> Callable[[], None]:
        """Remembers the queue as it is; the returned call puts it back, for a burst
        that was composed and then refused."""
        entries, deficit = list(self._entries), dict(self._deficit)
        rotation = {lane: list(flows) for lane, flows in self._rotation.items()}

        def restore() -> None:
            self._entries, self._deficit, self._rotation = entries, deficit, rotation
            self._handed = []

        return restore

    # ------------------------------------------------------------ choosing

    def choose(self, allowed: Callable[[Queued], bool]) -> int | None:
        """The index of the frame to send next, without taking it."""

        def sendable(e: Queued) -> bool:
            return self._quality_allows(e) and allowed(e)

        for lane in Lane:
            if lane is Lane.CONTROL:
                heads = self._heads(lane, sendable)
                if heads:
                    return min(heads.values())  # first in, first out
                continue
            for resend in (True, False):  # retransmissions first within the class
                heads = self._heads(lane, sendable, resend)
                if heads:
                    return heads[self._drr_pick(lane, heads)]
        return None

    def _quality_allows(self, entry: Queued) -> bool:
        """Whether the link quality lets ``entry`` go (spec 7.9, 11.6). Control
        always may. The classes pause whole lanes (PAUSED); very poor lets only a
        record that fits one frame with at most ``very_poor_limit`` bytes, so
        fragments and datagrams wait (decision 0077)."""
        if entry.lane is Lane.CONTROL:
            return True
        if entry.lane in PAUSED[self.quality]:
            return False
        if self.quality is not Quality.VERY_POOR:
            return True
        body = entry.frame.body
        return isinstance(body, RecordSingle) and len(body.record) <= self.very_poor_limit

    def take(self, index: int) -> Queued:
        """Removes the chosen frame and charges its flow. If its deficit does not
        cover it yet, the rounds it takes are played first: every waiting flow of
        the lane earns a quantum per round, as deficit round robin does, so a frame
        larger than the quantum waits its fair number of rounds (decision 0077)."""
        entry = self._entries.pop(index)
        if entry.lane is not Lane.CONTROL:
            rotation = self._rotation.get(entry.lane, [])
            rounds = self._rounds(entry.flow, len(entry.data))
            for flow in rotation:
                self._deficit[flow] = self._deficit.get(flow, 0) + rounds * self.quantum
            self._deficit[entry.flow] -= len(entry.data)
            i = rotation.index(entry.flow)  # the next visit starts after this flow
            rotation[:] = rotation[i + 1 :] + rotation[: i + 1]
        self._forget_idle()
        return entry

    def _heads(
        self, lane: Lane, allowed: Callable[[Queued], bool], resend: bool | None = None
    ) -> dict[Flow, int]:
        """The first sendable frame of each flow in ``lane``, by index; with
        ``resend``, only retransmissions (True) or only new data (False)."""
        heads: dict[Flow, int] = {}
        for i, e in enumerate(self._entries):
            if resend is not None and e.resend is not resend:
                continue
            if e.lane is lane and e.flow not in heads and allowed(e):
                heads[e.flow] = i
        return heads

    def _drr_pick(self, lane: Lane, heads: dict[Flow, int]) -> Flow:
        """Deficit round robin: the flow whose head frame is covered after the
        fewest rounds, the earliest in visiting order among equals. With no frame
        covered now, that is the flow DRR would serve after playing those rounds;
        a frame is never sent before its deficit covers it (decision 0077)."""
        order = [f for f in self._rotation.get(lane, []) if f in heads]
        order += [f for f in heads if f not in order]
        return min(
            order,
            key=lambda f: (self._rounds(f, len(self._entries[heads[f]].data)), order.index(f)),
        )

    def _rounds(self, flow: Flow, size: int) -> int:
        """Rounds of quanta ``flow`` still needs before its deficit covers ``size``."""
        short = size - self._deficit.get(flow, 0)
        return 0 if short <= 0 else -(-short // self.quantum)

    def _forget_idle(self) -> None:
        """A flow with nothing queued leaves its rotation and its deficit (DRR)."""
        waiting = {(e.lane, e.flow) for e in self._entries}
        for lane, rotation in self._rotation.items():
            for flow in [f for f in rotation if (lane, f) not in waiting]:
                rotation.remove(flow)
                self._deficit.pop(flow, None)
