# SPDX-License-Identifier: AGPL-3.0-or-later
"""Application API of the transport (Guide 6.5, spec 3.2, 7).

Applications import only this module (Guide 5); ProfileRef is re-exported here
so they never need pyrsos.link_api.
"""

import enum
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Protocol, TypeAlias

from pyrsos.link_api import ProfileRef

__all__ = [
    "Accept",
    "AppProfile",
    "Channel",
    "Decision",
    "IncomingRecord",
    "Outcome",
    "Priority",
    "ProfileRef",
    "Progress",
    "RecordHandler",
    "RecordResult",
    "RecordTicket",
    "Reject",
    "Transport",
]


class Priority(enum.IntEnum):
    INTERACTIVE = 1
    NORMAL = 2
    BULK = 3


class Outcome(enum.Enum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    DELIVERY_UNKNOWN = "delivery_unknown"
    NOT_SENT = "not_sent"


@dataclass(frozen=True, slots=True)
class RecordResult:
    outcome: Outcome
    reject_reason: int | None = None  # spec 7.4 reason byte; bit 7 = retryable


@dataclass(frozen=True, slots=True)
class IncomingRecord:
    channel: int
    record_id: int
    data: bytes
    peer: str


@dataclass(frozen=True, slots=True)
class Accept: ...


@dataclass(frozen=True, slots=True)
class Reject:
    reason: int  # 0x10-0x3F (| 0x80 if retryable)


Decision: TypeAlias = Accept | Reject
RecordHandler: TypeAlias = Callable[[IncomingRecord], Awaitable[Decision]]


@dataclass(frozen=True, slots=True)
class Progress:
    fragments_total: int
    fragments_held: int


class RecordTicket(Protocol):
    record_id: int

    def progress(self) -> Progress: ...
    async def result(self) -> RecordResult: ...
    async def cancel(self) -> None: ...


class Channel(Protocol):
    number: int
    peer: str
    peer_params: Mapping[int, bytes]  # peer's parameter TLVs (spec 6.4), read-only

    async def send_record(
        self, data: bytes, *, priority: Priority = Priority.NORMAL, expires_ms: int | None = None
    ) -> RecordTicket: ...
    async def send_datagram(self, data: bytes) -> None: ...
    async def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class AppProfile:
    profile_id: int
    version: int
    own_params: Mapping[int, bytes] = field(default_factory=lambda: MappingProxyType({}))
    on_record: RecordHandler | None = None
    on_datagram: Callable[[int, bytes], None] | None = None

    def __post_init__(self) -> None:
        # A frozen dataclass is only as immutable as its fields: copy the caller's
        # mapping into a read-only view so later changes to it cannot leak in.
        object.__setattr__(self, "own_params", MappingProxyType(dict(self.own_params)))


class Transport(Protocol):
    def register(self, profile: AppProfile) -> None: ...
    async def connect(self, peer: str, apps: Sequence[ProfileRef]) -> Sequence[Channel]: ...
