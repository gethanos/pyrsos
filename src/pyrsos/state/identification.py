# SPDX-License-Identifier: AGPL-3.0-or-later
"""Station identification in a session (spec 8.4; T3.5).

Discovery-envelope frames, DISCONNECT and CALLSIGN_ID carry the callsign in
clear ASCII. During a session the station sends CALLSIGN_ID when its
callsign has not been on the air for the configured interval, and, where
the operator's rules require it, once more when the session ends, even if
the link died. The interval and the end rule are local configuration: the
protocol does not assume that a callsign field satisfies any regulator.
"""

from __future__ import annotations

from dataclasses import dataclass

from pyrsos.codec import CallsignId, Frame, SessionHeader
from pyrsos.codec.registry import FrameType
from pyrsos.state.interface import CancelTimer, Event, SendFrame, StartTimer, Step, TimerFired

IDENTIFICATION_INTERVAL_MS = 600_000  # a local setting; 10 minutes by default


@dataclass(frozen=True, slots=True)
class IdentificationConfig:
    callsign: str
    interval_ms: int = IDENTIFICATION_INTERVAL_MS
    at_session_end: bool = True


@dataclass(frozen=True, slots=True)
class IdentificationState:
    session_id: int | None = None  # the session to identify in, while it lasts
    responder: bool = False


@dataclass(frozen=True, slots=True)
class SessionUp(Event):
    session_id: int
    responder: bool


@dataclass(frozen=True, slots=True)
class CallsignSent(Event):
    """A frame carrying this station's callsign went on the air: a discovery
    frame, DISCONNECT or CALLSIGN_ID. The interval runs from here."""


@dataclass(frozen=True, slots=True)
class SessionDown(Event):
    """The session ended, closed normally or with the link lost."""


@dataclass(frozen=True, slots=True)
class Identification:
    config: IdentificationConfig

    def step(
        self, state: IdentificationState, event: Event, now_ms: int
    ) -> Step[IdentificationState]:
        interval = StartTimer("callsign_id", now_ms + self.config.interval_ms)
        if isinstance(event, SessionUp):
            return Step(IdentificationState(event.session_id, event.responder), (interval,))
        if state.session_id is None:
            return Step(state)
        if isinstance(event, CallsignSent):
            return Step(state, (interval,))
        if isinstance(event, TimerFired) and event.name == "callsign_id":
            return Step(state, (self._send(state), interval))
        if isinstance(event, SessionDown):
            end = (self._send(state),) if self.config.at_session_end else ()
            return Step(IdentificationState(), (CancelTimer("callsign_id"), *end))
        return Step(state)

    def _send(self, state: IdentificationState) -> SendFrame:
        assert state.session_id is not None
        header = SessionHeader(FrameType.CALLSIGN_ID, state.session_id, 0, state.responder, False)
        return SendFrame(Frame(header, CallsignId(self.config.callsign)))
