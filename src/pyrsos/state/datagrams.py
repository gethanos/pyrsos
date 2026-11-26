# SPDX-License-Identifier: AGPL-3.0-or-later
"""Datagrams of one session (spec 7.8; T4.7).

A datagram fits one frame, is sent once, uses no credit and is never
acknowledged by the transport; the anti-replay window removes duplicates
before it gets here. It is available only when the session negotiated the
DATAGRAM capability (bit 1): without it a station sends none and discards
any it receives, as it does one on a channel that is not open.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from pyrsos.codec import Frame, SessionHeader
from pyrsos.codec.constants import SESSION_OVERHEAD
from pyrsos.codec.frames import Datagram
from pyrsos.codec.registry import FrameType
from pyrsos.state.channels import SessionEnding
from pyrsos.state.interface import Action, Event, SendFrame, Step
from pyrsos.state.receiver import ChannelUp
from pyrsos.state.records import ChannelGone
from pyrsos.state.session import FrameReceived

DATAGRAM_OVERHEAD = SESSION_OVERHEAD + 1  # the channel byte: payload up to MTU - 14


@dataclass(frozen=True, slots=True)
class DatagramConfig:
    session_id: int
    responder: bool  # this station's role: its DIR
    negotiated: bool  # capability bit 1 in the session's agreed capabilities
    mtu: int = 256


@dataclass(frozen=True, slots=True)
class DatagramState:
    open: frozenset[int] = frozenset()


@dataclass(frozen=True, slots=True)
class SendDatagram(Event):
    channel: int
    payload: bytes


@dataclass(frozen=True, slots=True)
class DatagramReceived(Action):
    """A datagram for the channel's application, as heard; no answer is sent."""

    channel: int
    payload: bytes


@dataclass(frozen=True, slots=True)
class DatagramRefused(Action):
    """``SendDatagram`` sent nothing: the capability is not negotiated, the
    channel is not open, or the payload does not fit one frame."""

    channel: int
    why: str


@dataclass(frozen=True, slots=True)
class Datagrams:
    config: DatagramConfig

    def step(self, state: DatagramState, event: Event, now_ms: int) -> Step[DatagramState]:
        if isinstance(event, ChannelUp):
            return Step(replace(state, open=state.open | {event.number}))
        if isinstance(event, ChannelGone):
            return Step(replace(state, open=state.open - {event.number}))
        if isinstance(event, SessionEnding):
            return Step(DatagramState())
        if isinstance(event, SendDatagram):
            return self._send(state, event)
        if isinstance(event, FrameReceived):
            return self._received(state, event.frame)
        return Step(state)

    def _send(self, state: DatagramState, event: SendDatagram) -> Step[DatagramState]:
        cfg = self.config
        if not cfg.negotiated:
            return Step(state, (DatagramRefused(event.channel, "capability"),))  # D01
        if event.channel not in state.open:
            return Step(state, (DatagramRefused(event.channel, "channel"),))
        if not 1 <= len(event.payload) <= cfg.mtu - DATAGRAM_OVERHEAD:
            return Step(state, (DatagramRefused(event.channel, "size"),))
        header = SessionHeader(FrameType.DATAGRAM, cfg.session_id, 0, cfg.responder, False)
        datagram = Frame(header, Datagram(event.channel, event.payload))
        return Step(state, (SendFrame(datagram, robust=False),))

    def _received(self, state: DatagramState, frame: Frame) -> Step[DatagramState]:
        h, body = frame.header, frame.body
        if not isinstance(body, Datagram) or not isinstance(h, SessionHeader):
            return Step(state)
        if h.session_id != self.config.session_id or h.dir_responder is self.config.responder:
            return Step(state)
        if not self.config.negotiated or body.channel not in state.open:
            return Step(state)  # spec 7.8: discarded (D01)
        return Step(state, (DatagramReceived(body.channel, body.payload),))
