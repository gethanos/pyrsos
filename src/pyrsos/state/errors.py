# SPDX-License-Identifier: AGPL-3.0-or-later
"""ERROR frames (spec 8.6; T3.5).

ERROR is sent only in a session, only for a frame that passed CRC and
session lookup, and at most once per offending sequence number; an ERROR
never triggers an ERROR. In v1 two cases require it: a record frame on
channel 0 or 255 (0x0003) and a record ID too far ahead (0x0005). Errors are
diagnostic: a received ERROR is reported and changes nothing else.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from pyrsos.codec import Error, Frame, SessionHeader
from pyrsos.codec.registry import FrameType
from pyrsos.state.interface import Event, Notify, SendFrame, Step
from pyrsos.state.session import FrameReceived

REMEMBERED = 64  # offending sequence numbers kept, as many as the anti-replay window


@dataclass(frozen=True, slots=True)
class ErrorState:
    reported: tuple[int, ...] = ()  # offending sequence numbers already answered, oldest first


@dataclass(frozen=True, slots=True)
class Offence(Event):
    """A frame of this session failed validation with an ERROR action
    (``DecodeError.action``); ``header`` is the offending frame's."""

    header: SessionHeader
    code: int


@dataclass(frozen=True, slots=True)
class ErrorReporter:
    session_id: int
    responder: bool  # this station's role, for DIR
    remembered: int = field(default=REMEMBERED)

    def step(self, state: ErrorState, event: Event, now_ms: int) -> Step[ErrorState]:
        if isinstance(event, Offence):
            return self._offence(state, event)
        if isinstance(event, FrameReceived):
            return self._received(state, event.frame)
        return Step(state)

    def _offence(self, state: ErrorState, event: Offence) -> Step[ErrorState]:
        h = event.header
        if h.session_id != self.session_id or h.type == FrameType.ERROR:
            return Step(state)  # spec 8.6: only in this session; never for an ERROR
        if h.sequence in state.reported:
            return Step(state)  # at most once per offending sequence number
        kept = deque(state.reported, maxlen=self.remembered)
        kept.append(h.sequence)
        header = SessionHeader(FrameType.ERROR, self.session_id, 0, self.responder, False)
        error = SendFrame(Frame(header, Error(event.code, h.type, h.sequence)))
        return Step(ErrorState(tuple(kept)), (error,))

    def _received(self, state: ErrorState, frame: Frame) -> Step[ErrorState]:
        h, body = frame.header, frame.body
        if (
            isinstance(h, SessionHeader)
            and h.session_id == self.session_id
            and isinstance(body, Error)
        ):
            return Step(state, (Notify("peer_error", body.code),))  # diagnostic only
        return Step(state)
