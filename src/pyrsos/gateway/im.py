# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pyrsos-IM in the gateway: the inbox and outbox on one station runtime and one
store (spec 10; T5.3).

The service registers the inbox as the Pyrsos-IM record handler, gives the
outbox the station's open Pyrsos-IM channels, passes it every record outcome,
and wakes it when a channel opens and once a minute for retries and expiry.
"""

from __future__ import annotations

from collections.abc import Callable

from pyrsos.apps.im import Inbox, max_text_param, peer_max_text
from pyrsos.apps.im.codec import MAX_TEXT_DEFAULT, MAX_TEXT_PARAM
from pyrsos.apps.im.outbox import Outbox
from pyrsos.codec import ProfileRef
from pyrsos.codec.registry import AppProfileId
from pyrsos.codec.tlv import Tlv
from pyrsos.gateway.store import Store
from pyrsos.state import AppSupport
from pyrsos.transport.runtime import Answer, ChannelLink, ReceivedRecord, StationRuntime

PYRSOS_IM = ProfileRef(AppProfileId.PYRSOS_IM, 1)
TICK_MS = 60_000


def _readable(params: tuple[Tlv, ...]) -> bool:
    try:
        peer_max_text((p.type, p.value) for p in params)
    except ValueError:
        return False
    return True


def im_support(max_text: int = MAX_TEXT_DEFAULT) -> AppSupport:
    """Pyrsos-IM as this station serves it: its longest text, and what it reads of a
    peer's parameters (spec 10.1)."""
    params = (Tlv(*max_text_param(max_text)),)
    return AppSupport(PYRSOS_IM, params, frozenset({MAX_TEXT_PARAM}), _readable)


class _RuntimeLink:
    def __init__(self, runtime: StationRuntime) -> None:
        self.runtime = runtime

    def channel_to(self, peer: str) -> ChannelLink | None:
        links = self.runtime.channels_to(peer, PYRSOS_IM)
        return links[0] if links else None

    def send(self, link: ChannelLink, record: bytes, expires_in_ms: int) -> int | None:
        return self.runtime.send_record(link.session, link.channel, record, expires_in_ms)


class ImService:
    def __init__(
        self,
        runtime: StationRuntime,
        store: Store,
        max_text: int = MAX_TEXT_DEFAULT,
        randbits: Callable[[int], int] | None = None,
    ) -> None:
        self.runtime = runtime
        self.store = store
        clock = runtime.clock
        self.inbox = Inbox(store, max_text)
        self.outbox = Outbox(
            store, _RuntimeLink(runtime), clock.monotonic_ms, clock.utc_s, randbits
        )
        self.max_text = max_text
        runtime.register_application(PYRSOS_IM, self._on_record)
        runtime.on_record_result(self.outbox.result)
        runtime.on_session_event(self._on_event)
        self.outbox.recover()
        self._tick()

    def _on_record(self, record: ReceivedRecord) -> Answer:
        return self.inbox.receive(record.peer, record.data, self.runtime.clock.utc_s())

    def _on_event(self, session: int | None, kind: str) -> None:
        if kind == "channel_open":
            # Heard while the runtime is handling its events: send once it is done
            # (decision 0063), at the same moment of simulated or real time.
            scheduler = self.runtime.scheduler
            scheduler.schedule(scheduler.now_ms, self.outbox.pump)
        elif kind == "closed" and session is not None:
            self.outbox.session_ended(session)

    def _tick(self) -> None:
        # The next one first: a store that fails this time does not end the retries.
        scheduler = self.runtime.scheduler
        scheduler.schedule(scheduler.now_ms + TICK_MS, self._tick)
        self.outbox.pump()

    def send(self, peer: str, text: str) -> int:
        """Queues a message to ``peer``; returns its UID."""
        return self.outbox.submit(peer, text)
