# SPDX-License-Identifier: AGPL-3.0-or-later
"""Codec contract (Guide 6.2). Frame bodies are in frames.py (T1.4, T1.5)."""

from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, TypeAlias

if TYPE_CHECKING:  # frames.py imports this module
    from pyrsos.codec.frames import Body


@dataclass(frozen=True, slots=True)
class DiscoveryHeader:
    type: int
    sequence: int
    source: str
    destination: str | None  # None = broadcast


@dataclass(frozen=True, slots=True)
class SessionHeader:
    type: int
    session_id: int
    sequence: int
    dir_responder: bool  # flags bit 0
    poll: bool  # flags bit 1
    packed: bool = False  # flags bit 2, on record data only


Header: TypeAlias = DiscoveryHeader | SessionHeader


@dataclass(frozen=True, slots=True)
class ProfileRef:
    """A link or application profile: 16-bit ID and 8-bit version (spec 5.8)."""

    profile_id: int
    version: int


@dataclass(frozen=True, slots=True)
class Frame:
    header: Header
    body: Body  # one frozen dataclass per frame type (frames.py)


class DecodeAction(enum.Enum):
    DISCARD = "discard"  # silent
    ERROR = "error"  # discard and send ERROR (spec 8.6)


class DecodeError(Exception):
    def __init__(self, rule: str, action: DecodeAction, error_code: int | None = None) -> None:
        super().__init__(rule)
        self.rule = rule  # spec reference, e.g. "5.4/8"
        self.action = action
        self.error_code = error_code


@dataclass(frozen=True, slots=True)
class DecodeContext:
    mtu: int
    discovery_max: int


class Codec(Protocol):
    def encode(self, frame: Frame) -> bytes: ...
    def decode(self, data: bytes, ctx: DecodeContext) -> Frame:
        """Steps 1-6 and 8 of spec 5.4; raises DecodeError. Checks that need
        session or station state belong to the transport: negotiation (step 4),
        destination, Session ID lookup and DIR (step 6), anti-replay (step 7)."""
