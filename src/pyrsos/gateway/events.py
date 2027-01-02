# SPDX-License-Identifier: AGPL-3.0-or-later
"""The gateway's events (spec 13.2; decision 0056; T5.6).

Every event has a sequence number, a type, its data and, when the station
knows the time, a UTC timestamp:

    {"seq": 42, "type": "message.delivered", "time": 1794916800,
     "data": {"uid": "0123456789abcdef", "to": "QD1ABC", ...}}

Types, as spec 13.2 names them:

- ``station.heard``: a station first heard, or its presence or reachability changed;
- ``session.<kind>``: every event of the session machines: ``request``,
  ``connected``, ``rejected``, ``declined``, ``failed``, ``frame_too_long``,
  ``cancelled``, ``closed``, ``link_lost``, ``resumed``, ``channel_open``,
  ``channel_closed``, ``channel_refused``, ``peer_error``, ``qsy_not_negotiated``;
  after ``request`` a call waits for the operator, unless the station answers it by
  itself (decision 0139);
- ``record.<outcome>``: a sent record's final outcome, ``record.accepted``,
  ``record.rejected``, ``record.delivery_unknown`` or ``record.not_sent``;
- ``message.queued``, ``message.sending``, ``message.delivered``,
  ``message.failed``, ``message.pending_retry``: an outbox message changing state;
  ``message.received``: a new message stored in the inbox;
- ``app.changed``: an app was updated, turned on or off, or removed; ``app.record``: a
  record came for one; ``app.result``: what became of one it sent (decision 0168);
  ``app.progress``: how many parts of it the other station holds (decision 0176);
- ``maps.changed``: a map with roads came, went or was replaced (decision 0179);
- ``radio.fault`` and ``radio.recovered``: a persistent radio, audio or adapter fault;
- ``radio.modem_ready``: the modem has its sound card, at the start or again;
- ``radio.tune_started``, then ``radio.tune_completed`` or ``radio.tune_failed``:
  a tune of the radio's built-in tuner (decision 0090);
- ``radio.transmit``: transmitting is blocked, ``state`` says why, or possible again, "ok";
- ``radio.working`` and ``radio.paused``: the dial is on the frequency the operator
  chose, or left it (decision 0119); ``radio.working`` also after a tune there, and
  ``radio.paused`` again at each further change of the dial or the mode (decision 0134);
- ``radio.pausing``, then ``radio.paused_by_operator``, and ``radio.continued``: the
  operator pauses the station and lets it go on (decision 0130);
- ``link.metrics``: what the modem reports about the link.

What a client sees follows its role: viewers get station, session, radio and
link events; users and operators also get record, message, app and maps events. An event
stream is only ever a view: nothing a client sends on it can cause a
transmission.

The bus keeps the last events, so a client that reconnects with the run
identifier and the sequence number of the last event it saw gets every later
event it missed. If some are no longer kept, or the gateway has restarted since
(its run identifier differs, and sequence numbers started again), the client is
told to resynchronise from the REST API. A client too slow to keep
up is disconnected rather than allowed to hold memory, and resumes the same way.
"""

from __future__ import annotations

import asyncio
import secrets
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pyrsos.apps.im.inbox import Received
from pyrsos.apps.im.outbox import OutboxEntry
from pyrsos.gateway.api.auth import Client
from pyrsos.gateway.apps import Apps
from pyrsos.gateway.im import ImService
from pyrsos.gateway.logs import FaultLog
from pyrsos.gateway.maps import Maps
from pyrsos.link_api import Metrics
from pyrsos.transport.runtime import RecordResult, StationRuntime

KEEP = 1_000  # events kept for clients that reconnect
LINK_EVERY_MS = 2_000  # link.metrics at most this often while the mode stays the same
QUEUE = 500  # events waiting for one client before it counts as too slow
NEEDS = {
    "station": "viewer",
    "session": "viewer",
    "radio": "viewer",
    "link": "viewer",
    "record": "user",
    "message": "user",
    "app": "user",
    "maps": "user",
}


@dataclass(frozen=True, slots=True)
class Event:
    seq: int
    type: str
    data: dict[str, Any]
    time: int | None = None

    def json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"seq": self.seq, "type": self.type, "data": self.data}
        if self.time is not None:
            out["time"] = self.time
        return out

    def visible_to(self, client: Client) -> bool:
        return client.may(NEEDS[self.type.split(".", 1)[0]])


@dataclass
class Subscription:
    client: Client
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[Event] = field(default_factory=lambda: asyncio.Queue(QUEUE))
    too_slow: bool = False

    def offer(self, event: Event) -> None:
        """Called on the subscription's own loop."""
        if self.too_slow or not event.visible_to(self.client):
            return
        try:
            self.queue.put_nowait(event)
        except asyncio.QueueFull:
            self.too_slow = True


class EventBus:
    def __init__(
        self,
        utc_s: Callable[[], int | None] = lambda: None,
        keep: int = KEEP,
        monotonic_ms: Callable[[], int] | None = None,
    ) -> None:
        self._utc = utc_s
        self._mono = monotonic_ms
        self._last_link: tuple[int, int | None] | None = None  # when, mode
        # Sequence numbers start again with every run of the gateway; the run
        # identifier tells a client whether its "since" still means anything.
        self.run = secrets.token_hex(8)
        self.seq = 0
        self.kept: deque[Event] = deque(maxlen=keep)
        self.subscriptions: list[Subscription] = []
        self._one = threading.Lock()  # the station and the maps publish from threads of their own
        self.listeners: list[Callable[[Event], None]] = []  # hear every event at once

    def publish(self, type_: str, data: dict[str, Any]) -> Event:
        if type_.split(".", 1)[0] not in NEEDS:
            raise ValueError(f"unknown event family: {type_}")
        with self._one:  # every client gets the events in the order of their numbers
            self.seq += 1
            event = Event(self.seq, type_, data, self._utc())
            self.kept.append(event)
            for sub in list(self.subscriptions):
                # The subscription may live on another thread's loop: hand it over there.
                try:
                    sub.loop.call_soon_threadsafe(sub.offer, event)
                except RuntimeError:  # its loop has closed: the client is gone
                    self.unsubscribe(sub)
        for listener in self.listeners:
            listener(event)
        return event

    def subscribe(self, client: Client, loop: asyncio.AbstractEventLoop) -> Subscription:
        sub = Subscription(client, loop)
        self.subscriptions.append(sub)
        return sub

    def unsubscribe(self, sub: Subscription) -> None:
        if sub in self.subscriptions:
            self.subscriptions.remove(sub)

    def since(self, seq: int, client: Client, run: str | None = None) -> list[Event] | None:
        """Events after ``seq`` (exclusive) this client may see, or None if the
        client must resynchronise: some are no longer kept, or ``seq`` belongs to
        another run of the gateway."""
        with self._one:
            if run != self.run or seq > self.seq:
                return None
            if seq == self.seq:
                return []
            if not self.kept or self.kept[0].seq > seq + 1:
                return None
            return [e for e in self.kept if e.seq > seq and e.visible_to(client)]

    # --------------------------------------------------------- the sources

    def attach(
        self,
        runtime: StationRuntime | None,
        im: ImService | None,
        faults: FaultLog | None = None,
        apps: Apps | None = None,
        maps: Maps | None = None,
    ) -> None:
        """Publishes what the station runtime, Pyrsos-IM, the apps, the maps and the fault log
        report; a station without a modem has neither runtime nor Pyrsos-IM (decision 0089)."""
        if runtime is not None:
            runtime.on_station(self._station)
            runtime.on_session_event(lambda key, kind: self._session(runtime, key, kind))
            runtime.on_record_result(self._record)
        if im is not None:
            im.outbox.listeners.append(self._message)
            im.inbox.listeners.append(self._received)
        if apps is not None:
            apps.listeners.append(lambda kind, data: self.publish(f"app.{kind}", data))
        if maps is not None:
            maps.listeners.append(self._maps)
        if faults is not None:
            faults.listeners.append(self._fault)

    def _station(self, callsign: str, presence: str, reachable: bool) -> None:
        self.publish(
            "station.heard", {"callsign": callsign, "presence": presence, "reachable": reachable}
        )

    def _session(self, runtime: StationRuntime, key: int | None, kind: str) -> None:
        session = runtime.sessions.get(key) if key is not None else None
        if session is None:
            return  # station-wide notices (channel access) are not session events
        self.publish(f"session.{kind}", {"id": key, "peer": session.peer})

    def _record(self, r: RecordResult) -> None:
        data: dict[str, Any] = {
            "session": r.session,
            "channel": r.channel,
            "record_id": r.record_id,
        }
        if r.reason is not None:
            data["reason"] = r.reason
        self.publish(f"record.{r.outcome}", data)

    def _message(self, e: OutboxEntry) -> None:
        self.publish(
            f"message.{e.state.value}",
            {
                "uid": f"{e.message.uid:016x}",
                "to": e.peer,
                "state": e.state.value,
                "reason": e.reason,
            },
        )

    def _maps(self) -> None:
        self.publish("maps.changed", {})

    def _received(self, r: Received) -> None:
        if r.outcome != "stored" or r.message is None:
            return  # duplicates and rejections change nothing a client shows
        m = r.message
        self.publish(
            "message.received",
            {"uid": f"{m.uid:016x}", "from": r.peer, "text": m.text, "created": m.created},
        )

    def _fault(self, kind: str, detail: str, duration_s: float | None) -> None:
        if duration_s is None:
            self.publish("radio.fault", {"kind": kind, "detail": detail})
        else:
            self.publish(
                "radio.recovered", {"kind": kind, "detail": detail, "duration_s": duration_s}
            )

    def link_metrics(
        self,
        snr_db: float | None,
        mode: int | None,
        quality: str | None = None,
        **report: object,
    ) -> None:
        """What the modem reports about the link; the gateway's adapter glue calls it
        with each received frame, and with the adapter's Metrics reports, whose
        further fields (goodput, decode counts, whether measured or estimated) come
        in ``report`` (decision 0078). Given a clock, it publishes at most every
        LINK_EVERY_MS unless the mode changes, so a busy link cannot flood clients."""
        if self._mono is not None:
            now = self._mono()
            last = self._last_link
            if last is not None and now - last[0] < LINK_EVERY_MS and last[1] == mode:
                return
            self._last_link = (now, mode)
        snr = None if snr_db is None else round(snr_db, 1)
        self.publish("link.metrics", {"snr_db": snr, "mode": mode, "quality": quality, **report})

    def adapter_metrics(self, m: Metrics, age_ms: int) -> None:
        """An adapter's Metrics report (spec 11.6), published as link.metrics with
        every field it carries, its age in milliseconds, and whether it was measured
        or estimated (decision 0081)."""
        self.link_metrics(
            m.snr_db,
            m.mode,
            m.quality,
            age_ms=age_ms,
            goodput_bps=m.goodput_bps,
            decode_ok=m.decode_ok,
            decode_fail=m.decode_fail,
            bandwidth_hz=m.bandwidth_hz,
            frame_error_rate=m.frame_error_rate,
            link_retransmissions=m.link_retransmissions,
            measured=m.measured,
        )
