# SPDX-License-Identifier: AGPL-3.0-or-later
"""The gateway's REST API (spec 13.2; Guide 3; decision 0054; T5.5).

Every endpoint needs a bearer token, whatever the client's address, so an
unauthenticated client gets nothing (G03). The gateway listens on localhost
unless the station file says otherwise, and then only with TLS (config.py).
Roles: viewer reads state, user submits and reads messages, operator controls
sessions. No endpoint exposes PTT or raw radio control.

A message submission must carry an ``Idempotency-Key`` header. The key is stored
with the message in one transaction before anything is queued; a repeated key
returns the existing message and never queues a second one (G01). Submissions
are rate-limited per client, and each client's open messages are capped.

Endpoints are ``async``, so they run on the event loop that also drives the
station runtime and never alongside it.
"""

from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, Field

from pyrsos.apps.im.outbox import OutboxEntry
from pyrsos.codec.callsign import is_canonical
from pyrsos.gateway.api.auth import Client, token_hash
from pyrsos.gateway.config import GatewayConfig
from pyrsos.gateway.im import PYRSOS_IM, ImService
from pyrsos.gateway.store import Store
from pyrsos.transport.runtime import SessionsUnavailable, StationRuntime

WINDOW_MS = 60_000


@dataclass
class Gateway:
    """What the API serves: one station."""

    config: GatewayConfig
    runtime: StationRuntime
    store: Store
    im: ImService
    version: str = "unknown"
    commit: str = "unknown"
    inhibited: Callable[[], str | None] = lambda: None
    _recent: dict[int, deque[int]] = field(default_factory=dict)

    def now(self) -> int:
        return self.runtime.clock.monotonic_ms()


class MessageIn(BaseModel):
    to: str = Field(min_length=1, max_length=12)
    text: str = Field(min_length=1)


class SessionIn(BaseModel):
    peer: str = Field(min_length=1, max_length=12)


def _uid(uid: int) -> str:
    return f"{uid:016x}"


def _outbound(e: OutboxEntry) -> dict[str, Any]:
    return {
        "uid": _uid(e.message.uid),
        "to": e.peer,
        "text": e.message.text,
        "created": e.message.created,
        "state": e.state.value,
        "reason": e.reason,
    }


def create_app(gw: Gateway) -> FastAPI:
    app = FastAPI(title="Pyrsos gateway", version=gw.version, docs_url=None, redoc_url=None)

    async def client(authorization: Annotated[str | None, Header()] = None) -> Client:
        scheme, _, token = (authorization or "").partition(" ")
        found = (
            gw.store.client_by_token(token_hash(token))
            if scheme.lower() == "bearer" and token
            else None
        )
        if found is None:
            raise HTTPException(
                401, "a valid bearer token is required", {"WWW-Authenticate": "Bearer"}
            )
        return Client(*found)

    def role(needed: str) -> Callable[[Client], Awaitable[Client]]:
        async def check(c: Annotated[Client, Depends(client)]) -> Client:
            if not c.may(needed):
                raise HTTPException(403, f"needs the {needed} role")
            return c

        return check

    Viewer = Annotated[Client, Depends(role("viewer"))]
    User = Annotated[Client, Depends(role("user"))]
    Operator = Annotated[Client, Depends(role("operator"))]

    @app.get("/api/v1/status")
    async def status(c: Viewer) -> dict[str, Any]:
        rt = gw.runtime
        open_sessions = [s for s in rt.sessions.values() if s.state.phase.value != "closed"]
        return {
            "callsign": gw.config.callsign,
            "version": gw.version,
            "commit": gw.commit,
            "transmit": gw.inhibited() or "ok",
            "sessions": len(open_sessions),
            "you": {"name": c.name, "role": c.role},
        }

    @app.get("/api/v1/radio")
    async def radio(c: Viewer) -> dict[str, Any]:
        return {
            "kind": gw.config.radio.kind,
            "model": gw.config.radio.model,
            "transmit": gw.inhibited() or "ok",
        }

    @app.get("/api/v1/stations")
    async def stations(c: Viewer) -> list[dict[str, Any]]:
        now = gw.runtime.now()
        table = gw.runtime.presence
        return [
            {"callsign": call, "presence": table.presence(call, now).value}
            for call in table.recent(now)
        ]

    @app.get("/api/v1/sessions")
    async def sessions(c: Viewer) -> list[dict[str, Any]]:
        return [
            {"id": s.key, "peer": s.peer, "state": s.state.phase.value, "responder": s.responder}
            for s in gw.runtime.sessions.values()
        ]

    @app.post("/api/v1/sessions", status_code=201)
    async def connect(body: SessionIn, c: Operator, response: Response) -> dict[str, Any]:
        if not is_canonical(body.peer):
            raise HTTPException(422, "not a valid callsign")
        for s in gw.runtime.sessions.values():  # a repeated request: the session it opened
            if s.peer == body.peer and s.state.phase.value != "closed" and not s.responder:
                response.status_code = 200
                return {"id": s.key, "peer": body.peer, "state": s.state.phase.value}
        try:
            key = gw.runtime.connect(body.peer, (PYRSOS_IM,))
        except SessionsUnavailable as e:
            raise HTTPException(
                503, str(e), {"Retry-After": str(max(1, e.retry_after_s))}
            ) from None
        return {"id": key, "peer": body.peer, "state": gw.runtime.sessions[key].state.phase.value}

    @app.delete("/api/v1/sessions/{key}", status_code=204)
    async def disconnect(key: int, c: Operator) -> None:
        if key not in gw.runtime.sessions:
            raise HTTPException(404, "no such session")
        gw.runtime.disconnect(key)

    @app.get("/api/v1/messages")
    async def messages(c: User) -> dict[str, Any]:
        return {
            "outbox": [_outbound(e) for e in gw.store.outbox_all()],
            "inbox": [
                {
                    "uid": _uid(m.uid),
                    "from": peer,
                    "text": m.text,
                    "created": m.created,
                    "arrived": arrived,
                }
                for peer, m, arrived in gw.store.inbox()
            ],
        }

    @app.post("/api/v1/messages", status_code=202)
    async def submit(
        body: MessageIn,
        c: User,
        response: Response,
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        if not idempotency_key or len(idempotency_key) > 128:
            raise HTTPException(400, "an Idempotency-Key header of 1 to 128 characters is required")
        if not is_canonical(body.to):
            raise HTTPException(422, "not a valid callsign")
        if len(body.text.encode("utf-8")) > 4096:
            raise HTTPException(422, "text longer than 4096 bytes")
        _rate_limit(gw, c)
        if gw.store.outbox_open_count(c.id) >= gw.config.api.max_queued:
            raise HTTPException(
                429, "too many messages waiting for this client", {"Retry-After": "60"}
            )
        entry, new = gw.im.outbox.submit_once(c.id, idempotency_key, body.to, body.text)
        if not new and (entry.peer, entry.message.text) != (body.to, body.text):
            raise HTTPException(409, "this Idempotency-Key was used for a different message")
        if not new:
            response.status_code = 200  # the same submission again: its current state
        return _outbound(gw.store.outbox_entry(entry.id))

    return app


def _rate_limit(gw: Gateway, c: Client) -> None:
    """At most N submissions per client in any minute (spec 13.2)."""
    now = gw.now()
    recent = gw._recent.setdefault(c.id, deque())
    while recent and now - recent[0] >= WINDOW_MS:
        recent.popleft()
    if len(recent) >= gw.config.api.submissions_per_minute:
        wait = (recent[0] + WINDOW_MS - now + 999) // 1000
        raise HTTPException(429, "too many submissions", {"Retry-After": str(wait)})
    recent.append(now)
