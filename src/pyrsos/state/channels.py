# SPDX-License-Identifier: AGPL-3.0-or-later
"""Channels of one session (spec 7.1, 5.7, 9.3; T3.3).

The initiator opens channels 1-127 and the responder 128-254, so both can
open at once without glare. Channels from session setup are numbered 1, 2,
3 ... in request order. A CHANNEL_OPEN gets a CHANNEL_OPEN_REPLY whose status
says why it was refused; a duplicate OPEN for an open channel with the same
profile gets the cached reply. A CHANNEL_CLOSE is answered with a CLOSE for
the same channel, and closing is retried a bounded number of times. Records
in flight on a closing channel end REJECTED 0x03, which the record machines
learn from ``ChannelClosed``.
"""

from __future__ import annotations

import enum
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType

from pyrsos.codec import (
    ChannelClose,
    ChannelOpen,
    ChannelOpenReply,
    Frame,
    ProfileRef,
    SessionHeader,
)
from pyrsos.codec.constants import (
    CHANNEL_INITIATOR_MAX,
    CHANNEL_INITIATOR_MIN,
    CHANNEL_RESPONDER_MAX,
    CHANNEL_RESPONDER_MIN,
)
from pyrsos.codec.frames import Body, ChannelRequest, ChannelResult
from pyrsos.codec.registry import ChannelCloseReason, ChannelStatus, FrameType
from pyrsos.codec.tlv import Tlv
from pyrsos.state.interface import (
    Action,
    CancelTimer,
    Event,
    Notify,
    SendFrame,
    StartBackoff,
    Step,
    TimerFired,
)
from pyrsos.state.session import RESPONSE_WAIT_MS, FrameReceived

OPEN_RETRIES = 3  # bounded like CHANNEL_CLOSE (spec 7.1)
CLOSE_RETRIES = 3  # spec 7.1 simulation default
RETRY_WAIT_MS = RESPONSE_WAIT_MS  # as for every control frame (decision 0031)
MAX_OPEN = 8  # channels open at once before "resource limit"
REUSE_QUARANTINE_MS = 600_000  # a closed number is not opened again within this time
REFUSAL_CACHE_MS = 120_000  # a refused OPEN's reply is resent to its duplicates this long


@dataclass(frozen=True, slots=True)
class AppSupport:
    """An application profile this station serves on a channel."""

    app: ProfileRef
    params: tuple[Tlv, ...] = ()  # this station's own parameter TLVs (spec 6.4)
    understood: frozenset[int] = frozenset()  # parameter base types the application reads
    # whether it can read the values of a peer's parameters
    readable: Callable[[tuple[Tlv, ...]], bool] = lambda params: True


@dataclass(frozen=True, slots=True)
class ChannelConfig:
    responder: bool  # this station's role, which fixes its number range and DIR
    session_id: int
    apps: tuple[AppSupport, ...] = ()
    max_open: int = MAX_OPEN


class ChannelPhase(enum.Enum):
    OPENING = "opening"
    OPEN = "open"
    CLOSING = "closing"
    CLOSED = "closed"


@dataclass(frozen=True, slots=True)
class Channel:
    number: int
    app: ProfileRef
    phase: ChannelPhase
    ours: bool  # this station opened it
    own_params: tuple[Tlv, ...] = ()
    peer_params: tuple[Tlv, ...] = ()
    reply: ChannelOpenReply | None = None  # cached, for a duplicate OPEN (spec 9.3)
    attempts: int = 0
    reason: int = 0  # close reason while CLOSING
    closed_by_us: bool = False
    closed_ms: int | None = None  # when it closed, for the reuse quarantine
    refused: bool = False  # never opened: a refused OPEN, kept to answer its duplicates


@dataclass(frozen=True, slots=True)
class ChannelsState:
    channels: Mapping[int, Channel] = field(default_factory=lambda: MappingProxyType({}))
    last_opened: int = 0  # the number this station opened last; the next one follows it

    def get(self, number: int) -> Channel | None:
        return self.channels.get(number)

    def open_numbers(self) -> list[int]:
        return sorted(n for n, c in self.channels.items() if c.phase is ChannelPhase.OPEN)

    def of(self, app: ProfileRef) -> list[Channel]:
        """The channels of ``app`` that are open, then those this station is opening."""
        return [
            self.channels[n]
            for phase in (ChannelPhase.OPEN, ChannelPhase.OPENING)
            for n in sorted(self.channels)
            if self.channels[n].app == app and self.channels[n].phase is phase
        ]

    def _with(self, channel: Channel) -> ChannelsState:
        return replace(self, channels=MappingProxyType({**self.channels, channel.number: channel}))


# ------------------------------------------------------------------- events


@dataclass(frozen=True, slots=True)
class SetupChannels(Event):
    """The channels requested and answered in session setup (spec 6.3, 6.4)."""

    requests: tuple[ChannelRequest, ...]
    results: tuple[ChannelResult, ...]


@dataclass(frozen=True, slots=True)
class OpenChannel(Event):
    app: ProfileRef


@dataclass(frozen=True, slots=True)
class CloseChannel(Event):
    number: int
    reason: int = ChannelCloseReason.NORMAL


@dataclass(frozen=True, slots=True)
class SessionEnding(Event):
    """The session is closing: every channel ends (reason 3, spec 7.1)."""


# ------------------------------------------------------------------ actions


@dataclass(frozen=True, slots=True)
class ChannelClosed(Action):
    """The channel's lifetime ended: its records and datagrams end (spec 7.1, H02),
    and nothing of them still waiting for the channel may go out (decision 0074)."""

    number: int


@dataclass(frozen=True, slots=True)
class WithdrawControl(Action):
    """A channel transaction is complete: copies of its OPEN or CLOSE still waiting
    for the channel are obsolete and must not go out (decision 0074). The channel
    machine decides when; the runtime removes them from its queue."""

    number: int
    frame_type: FrameType


# -------------------------------------------------------------- the machine


def _range(responder: bool) -> range:
    if responder:
        return range(CHANNEL_RESPONDER_MIN, CHANNEL_RESPONDER_MAX + 1)
    return range(CHANNEL_INITIATOR_MIN, CHANNEL_INITIATOR_MAX + 1)


def _understood(params: tuple[Tlv, ...], support: AppSupport) -> bool:
    """Spec 5.7: a critical parameter the application does not read refuses the channel, and
    so does one whose value it cannot read."""
    known = all(not t.critical or t.base in support.understood for t in params)
    return known and support.readable(params)


def answer_to(
    app: ProfileRef, params: tuple[Tlv, ...], apps: tuple[AppSupport, ...]
) -> ChannelResult:
    """This station's answer to a peer that asks for a channel, in session setup and in a
    CHANNEL_OPEN alike (spec 5.7, 6.4, 7.1)."""
    support = next((s for s in apps if s.app == app), None)
    if support is None:
        if any(s.app.profile_id == app.profile_id for s in apps):
            return ChannelResult(ChannelStatus.UNSUPPORTED_VERSION, ())
        return ChannelResult(ChannelStatus.UNSUPPORTED_APPLICATION_PROFILE, ())
    if not _understood(params, support):
        return ChannelResult(ChannelStatus.UNSUPPORTED_VERSION, ())
    return ChannelResult(ChannelStatus.ACCEPTED, support.params)


@dataclass(frozen=True, slots=True)
class Channels:
    config: ChannelConfig

    def step(self, state: ChannelsState, event: Event, now_ms: int) -> Step[ChannelsState]:
        if isinstance(event, SetupChannels):
            return self._setup(state, event)
        if isinstance(event, OpenChannel):
            return self._open(state, event.app, now_ms)
        if isinstance(event, CloseChannel):
            return self._close(state, event.number, event.reason)
        if isinstance(event, SessionEnding):
            return self._end_all(state, now_ms)
        if isinstance(event, TimerFired):
            return self._timer(state, event.name, now_ms)
        if isinstance(event, FrameReceived):
            return self._frame(state, event.frame, now_ms)
        return Step(state)

    # -------------------------------------------------------------- helpers

    def _support(self, app: ProfileRef) -> AppSupport | None:
        return next((s for s in self.config.apps if s.app == app), None)

    def _send(self, body: Body, ftype: FrameType) -> SendFrame:
        header = SessionHeader(ftype, self.config.session_id, 0, self.config.responder, False)
        return SendFrame(Frame(header, body))

    def _active(self, state: ChannelsState) -> int:
        return sum(1 for c in state.channels.values() if c.phase is not ChannelPhase.CLOSED)

    # ---------------------------------------------------------------- setup

    def _setup(self, state: ChannelsState, event: SetupChannels) -> Step[ChannelsState]:
        new: ChannelsState = state
        actions: list[Action] = []
        for number, (req, res) in enumerate(
            zip(event.requests, event.results, strict=True), start=1
        ):
            if res.status != ChannelStatus.ACCEPTED:
                continue
            support = self._support(req.app)
            ours = not self.config.responder  # the initiator requested them
            own, peer = (req.params, res.params) if ours else (res.params, req.params)
            channel = Channel(number, req.app, ChannelPhase.OPEN, ours, own, peer)
            new = new._with(channel)
            # An application may have been withdrawn since the channel was asked for or accepted.
            if support is None or (ours and not _understood(res.params, support)):
                step = self._close(new, number, ChannelCloseReason.APPLICATION_ERROR)
                new, actions = step.state, [*actions, *step.actions]
            else:
                actions.append(Notify("channel_open", number))
        return Step(new, tuple(actions))

    # ----------------------------------------------------------------- open

    def _open(self, state: ChannelsState, app: ProfileRef, now_ms: int) -> Step[ChannelsState]:
        support = self._support(app)
        free = self._next_number(state, now_ms)
        if support is None or free is None or self._active(state) >= self.config.max_open:
            return Step(state, (Notify("channel_refused", None, None),))
        channel = Channel(free, app, ChannelPhase.OPENING, True, support.params)
        state = replace(state, last_opened=free)
        actions = (
            self._send(ChannelOpen(free, app, support.params), FrameType.CHANNEL_OPEN),
            StartBackoff(f"open:{free}", RETRY_WAIT_MS, 0),
        )
        return Step(state._with(channel), actions)

    def _next_number(self, state: ChannelsState, now_ms: int) -> int | None:
        """The first usable number after the last one opened, wrapping around.

        Record IDs start at 0 on every channel (spec 7.2), so a late frame from
        a closed channel must never reach a new channel with the same number.
        Numbers rotate through the range, and a closed number waits out the
        quarantine before it is used again (decision 0026)."""
        numbers = list(_range(self.config.responder))
        start = numbers.index(state.last_opened) + 1 if state.last_opened in numbers else 0
        for number in numbers[start:] + numbers[:start]:
            channel = state.get(number)
            if channel is None:
                return number
            if channel.phase is ChannelPhase.CLOSED:
                closed = channel.closed_ms if channel.closed_ms is not None else now_ms
                if now_ms - closed >= REUSE_QUARANTINE_MS:
                    return number
        return None

    def _on_open(self, state: ChannelsState, body: ChannelOpen, now_ms: int) -> Step[ChannelsState]:
        """Spec 7.1, 9.3: a duplicate OPEN gets its transaction's cached reply, an
        acceptance while the channel lives, a refusal for REFUSAL_CACHE_MS; a number
        that closed less than REUSE_QUARANTINE_MS ago is not opened again, so no late
        frame of its old lifetime can reach a new one (decision 0074)."""
        number, existing = body.channel, state.get(body.channel)
        in_use = ChannelStatus.CHANNEL_NUMBER_IN_USE_OR_OUT_OF_RANGE
        if existing is not None and existing.phase is not ChannelPhase.CLOSED:
            if not existing.ours and existing.app == body.app and existing.reply is not None:
                return Step(state, (self._send(existing.reply, FrameType.CHANNEL_OPEN_REPLY),))
            return self._refuse(state, number, body.app, in_use, now_ms)
        if existing is not None and existing.closed_ms is not None:
            since = now_ms - existing.closed_ms
            if existing.refused:
                if existing.app == body.app and since < REFUSAL_CACHE_MS:
                    assert existing.reply is not None
                    return Step(state, (self._send(existing.reply, FrameType.CHANNEL_OPEN_REPLY),))
            elif since < REUSE_QUARANTINE_MS:
                return self._refuse(state, number, body.app, in_use, now_ms)
        if number not in _range(not self.config.responder):  # 0, 255 or this station's range
            return self._refuse(state, number, body.app, in_use, now_ms)
        answer = answer_to(body.app, body.params, self.config.apps)
        if answer.status != ChannelStatus.ACCEPTED:
            return self._refuse(state, number, body.app, answer.status, now_ms)
        if self._active(state) >= self.config.max_open:
            return self._refuse(state, number, body.app, ChannelStatus.RESOURCE_LIMIT, now_ms)
        reply = ChannelOpenReply(number, ChannelStatus.ACCEPTED, answer.params)
        channel = Channel(
            number, body.app, ChannelPhase.OPEN, False, answer.params, body.params, reply
        )
        actions = (self._send(reply, FrameType.CHANNEL_OPEN_REPLY), Notify("channel_open", number))
        return Step(state._with(channel), actions)

    def _refuse(
        self, state: ChannelsState, number: int, app: ProfileRef, status: int, now_ms: int
    ) -> Step[ChannelsState]:
        """Answers an OPEN with a refusal, kept for its duplicates (spec 9.3), unless
        the number belongs to a channel that is open or in quarantine: that record
        stays as it is."""
        reply = ChannelOpenReply(number, status, ())
        existing = state.get(number)
        keep = existing is not None and not existing.refused
        if not keep:
            refused = Channel(
                number, app, ChannelPhase.CLOSED, False, reply=reply, closed_ms=now_ms, refused=True
            )
            state = state._with(refused)
        return Step(state, (self._send(reply, FrameType.CHANNEL_OPEN_REPLY),))

    def _on_reply(
        self, state: ChannelsState, body: ChannelOpenReply, now_ms: int
    ) -> Step[ChannelsState]:
        channel = state.get(body.channel)
        if channel is None or not channel.ours or channel.phase is not ChannelPhase.OPENING:
            return Step(state)
        cancel = CancelTimer(f"open:{channel.number}")
        withdraw = WithdrawControl(channel.number, FrameType.CHANNEL_OPEN)
        if body.status != ChannelStatus.ACCEPTED:
            closed = replace(channel, phase=ChannelPhase.CLOSED, closed_ms=now_ms)
            return Step(
                state._with(closed),
                (cancel, withdraw, Notify("channel_refused", channel.number, body.status)),
            )
        opened = replace(channel, phase=ChannelPhase.OPEN, peer_params=body.params, attempts=0)
        support = self._support(channel.app)
        assert support is not None
        if not _understood(body.params, support):  # spec 5.7: the opener closes, reason 1
            step = self._close(
                state._with(opened), channel.number, ChannelCloseReason.APPLICATION_ERROR
            )
            return Step(step.state, (cancel, withdraw, *step.actions))
        return Step(state._with(opened), (cancel, withdraw, Notify("channel_open", channel.number)))

    # ---------------------------------------------------------------- close

    def _close(self, state: ChannelsState, number: int, reason: int) -> Step[ChannelsState]:
        channel = state.get(number)
        if channel is None or channel.phase in (ChannelPhase.CLOSING, ChannelPhase.CLOSED):
            return Step(state)
        closing = replace(
            channel, phase=ChannelPhase.CLOSING, reason=reason, attempts=0, closed_by_us=True
        )
        return Step(
            state._with(closing),
            (
                CancelTimer(f"open:{number}"),
                self._send(ChannelClose(number, reason), FrameType.CHANNEL_CLOSE),
                StartBackoff(f"close:{number}", RETRY_WAIT_MS, 0),
                ChannelClosed(number),
            ),
        )

    def _on_close(
        self, state: ChannelsState, body: ChannelClose, now_ms: int
    ) -> Step[ChannelsState]:
        channel = state.get(body.channel)
        if channel is None:
            return Step(state)
        if channel.phase is ChannelPhase.CLOSING:  # the peer's answer to our CLOSE
            done = replace(channel, phase=ChannelPhase.CLOSED, closed_ms=now_ms)
            return Step(
                state._with(done),
                (
                    CancelTimer(f"close:{channel.number}"),
                    WithdrawControl(channel.number, FrameType.CHANNEL_CLOSE),
                    Notify("channel_closed", channel.number),
                ),
            )
        answer = self._send(ChannelClose(channel.number, body.reason), FrameType.CHANNEL_CLOSE)
        if channel.phase is ChannelPhase.CLOSED:
            # A duplicate of the peer's CLOSE gets the answer again; a late copy of
            # the peer's answer to our own CLOSE gets nothing, so CLOSEs never ping-pong.
            return Step(state, () if channel.closed_by_us else (answer,))
        done = replace(channel, phase=ChannelPhase.CLOSED, closed_by_us=False, closed_ms=now_ms)
        return Step(
            state._with(done),
            (
                CancelTimer(f"open:{channel.number}"),
                answer,
                ChannelClosed(channel.number),
                Notify("channel_closed", channel.number, body.reason),
            ),
        )

    def _end_all(self, state: ChannelsState, now_ms: int) -> Step[ChannelsState]:
        actions: list[Action] = []
        new = state
        for number, channel in sorted(state.channels.items()):
            if channel.phase is ChannelPhase.CLOSED:
                continue
            closed = replace(
                channel, phase=ChannelPhase.CLOSED, closed_by_us=True, closed_ms=now_ms
            )
            new = new._with(closed)
            actions += [CancelTimer(f"open:{number}"), CancelTimer(f"close:{number}")]
            if channel.phase is not ChannelPhase.CLOSING:  # a closing channel already reported it
                actions.append(ChannelClosed(number))
        return Step(new, tuple(actions))

    # --------------------------------------------------------------- timers

    def _timer(self, state: ChannelsState, name: str, now_ms: int) -> Step[ChannelsState]:
        kind, _, number_text = name.partition(":")
        if kind not in ("open", "close") or not number_text.isdigit():
            return Step(state)
        channel = state.get(int(number_text))
        if channel is None:
            return Step(state)
        if kind == "open" and channel.phase is ChannelPhase.OPENING:
            if channel.attempts >= OPEN_RETRIES:
                failed = replace(channel, phase=ChannelPhase.CLOSED, closed_ms=now_ms)
                withdraw = WithdrawControl(channel.number, FrameType.CHANNEL_OPEN)
                notify = Notify("channel_refused", channel.number, None)
                return Step(state._with(failed), (withdraw, notify))
            again = replace(channel, attempts=channel.attempts + 1)
            open_body = ChannelOpen(channel.number, channel.app, channel.own_params)
            return Step(
                state._with(again),
                (
                    self._send(open_body, FrameType.CHANNEL_OPEN),
                    StartBackoff(name, RETRY_WAIT_MS, 0),
                ),
            )
        if kind == "close" and channel.phase is ChannelPhase.CLOSING:
            if channel.attempts >= CLOSE_RETRIES:  # spec 7.1: bounded, then closed regardless
                done = replace(channel, phase=ChannelPhase.CLOSED, closed_ms=now_ms)
                withdraw = WithdrawControl(channel.number, FrameType.CHANNEL_CLOSE)
                return Step(state._with(done), (withdraw, Notify("channel_closed", channel.number)))
            again = replace(channel, attempts=channel.attempts + 1)
            close_body = ChannelClose(channel.number, channel.reason)
            return Step(
                state._with(again),
                (
                    self._send(close_body, FrameType.CHANNEL_CLOSE),
                    StartBackoff(name, RETRY_WAIT_MS, 0),
                ),
            )
        return Step(state)

    # --------------------------------------------------------------- frames

    def _frame(self, state: ChannelsState, frame: Frame, now_ms: int) -> Step[ChannelsState]:
        h = frame.header
        peer_dir = not self.config.responder
        if (
            not isinstance(h, SessionHeader)
            or h.session_id != self.config.session_id
            or h.dir_responder is not peer_dir
        ):
            return Step(state)
        body = frame.body
        if isinstance(body, ChannelOpen):
            return self._on_open(state, body, now_ms)
        if isinstance(body, ChannelOpenReply):
            return self._on_reply(state, body, now_ms)
        if isinstance(body, ChannelClose):
            return self._on_close(state, body, now_ms)
        return Step(state)
