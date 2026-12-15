# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup mode: the gateway before its station file exists (decision 0094).

The gateway started with a station file path where no file exists serves the
web interface and the setup endpoints on 127.0.0.1 only, and answers every
other endpoint 503 ``setup_mode``. It opens the store the station file will
name and nothing else: no radio, no modem, no runtime.

Every setup request passes four checks (``local_only``): the connection comes
from a loopback address as the socket reports it; its ``Host`` names a loopback
host; it carries no ``Forwarded``, ``X-Forwarded-For`` or ``X-Real-IP``; and an
``Origin``, where sent, is the gateway's own. A request that fails one answers
403 ``setup_local_only`` and is logged. Request bodies must be JSON, and no
CORS headers are sent.

The setup code (``SetupCode``) is 128 random bits made for each run, kept in
memory only and printed on standard output, never logged or stored. Claiming
it issues the first operator token; checking the code, counting a wrong one and
consuming a right one happen in one step under one lock. Five wrong codes
discard it until the gateway is started again; a claimed code cannot be claimed
again.
"""

from __future__ import annotations

import hmac
import ipaddress
import logging
import secrets
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from pyrsos.gateway.api.app import (
    CLOSE_TRY_AGAIN,
    SECURITY_HEADERS,
    STORE_UNAVAILABLE,
    UI_FILES,
    BodyLimit,
    _ui_file,
)
from pyrsos.gateway.api.auth import new_token, token_hash
from pyrsos.gateway.logs import LOGGER
from pyrsos.gateway.store import Store, StoreFailed

SETUP_MODE = "setup_mode"
LOCAL_ONLY = "setup_local_only"
CODE_WRONG = "setup_code_wrong"
CODE_GONE = "setup_code_unavailable"  # claimed, or discarded after too many wrong codes
NAME_TAKEN = "client_name_taken"
NOT_JSON = "json_required"
WRONG_CODES_ALLOWED = 5
LOOPBACK_NAMES = ("127.0.0.1", "localhost", "[::1]")
PROXY_HEADERS = ("forwarded", "x-forwarded-for", "x-real-ip")

log = logging.getLogger(LOGGER)


def is_loopback(address: str) -> bool:
    """127.0.0.0/8 or ::1, either also written as an IPv4-mapped IPv6 address."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def _loopback_host(host: str, port: int | None) -> bool:
    """A loopback host name, with or without a port; with ``port``, only that one."""
    host = host.lower()
    for name in LOOPBACK_NAMES:
        if host == name and port is None:
            return True
        if host.startswith(name + ":"):
            given = host[len(name) + 1 :]
            if given.isdigit() and (port is None or int(given) == port):
                return True
    return False


def refusal(scope_client: Any, headers: dict[str, str], port: int) -> str | None:
    """Why a setup request fails decision 0094's checks, or None when all hold.
    ``headers`` has lower-case names; ``port`` is the one the gateway serves."""
    peer = scope_client[0] if scope_client else None
    if peer is None or not is_loopback(peer):
        return f"the connection comes from {peer}, not from this machine"
    host = headers.get("host", "")
    if not _loopback_host(host, None):
        return f"the Host header names {host!r}, not this machine"
    for name in PROXY_HEADERS:
        if name in headers:
            return f"the request carries {name}, so a proxy relayed it"
    origin = headers.get("origin")
    if origin is not None:
        scheme, sep, rest = origin.partition("://")
        if scheme != "http" or not sep or not _loopback_host(rest, port):
            return f"the Origin {origin!r} is not this gateway's"
    return None


@dataclass
class SetupCode:
    """The one-time setup code of this run, in memory only."""

    value: str = field(default_factory=lambda: secrets.token_hex(16))  # 128 bits
    wrong: int = 0
    spent: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def shown(self) -> str:
        """The code as printed: eight groups of four hexadecimal digits."""
        return "-".join(self.value[i : i + 4] for i in range(0, len(self.value), 4))

    def claim(self, given: str, name: str, store: Store) -> str:
        """Checks ``given``; a right code issues the first operator token, which is
        returned once. Raises HTTPException 403 for a wrong or spent code, 409 for a
        client name in use. Never logs the code, given or right."""
        typed = "".join(c for c in given.lower() if c not in "- ")
        with self._lock:
            if self.spent:
                raise HTTPException(403, CODE_GONE)
            if not hmac.compare_digest(typed.encode(), self.value.encode()):
                self.wrong += 1
                left = WRONG_CODES_ALLOWED - self.wrong
                if left <= 0:
                    self.spent = True
                    log.warning(
                        "setup: wrong setup code; the code is discarded after %d wrong codes,"
                        " restart the gateway for a new one",
                        WRONG_CODES_ALLOWED,
                    )
                else:
                    log.warning("setup: wrong setup code (%d more allowed)", left)
                raise HTTPException(403, CODE_WRONG)
            if store.client_by_name(name) is not None:
                raise HTTPException(409, NAME_TAKEN)
            token = new_token()
            store.client_add(name, "operator", token_hash(token), None)
            self.spent = True
            log.info("setup: the setup code was claimed by client %r (operator)", name)
            return token


class ClaimIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=64)


@dataclass
class SetupMode:
    """What the gateway serves in setup mode."""

    store: Store
    port: int
    code: SetupCode = field(default_factory=SetupCode)


def _json_body(request: Request) -> None:
    media = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if media != "application/json":
        raise HTTPException(415, NOT_JSON)


def create_setup_app(setup: SetupMode) -> FastAPI:
    app = FastAPI(title="Pyrsos gateway, setup mode", docs_url=None, redoc_url=None)
    app.add_middleware(BodyLimit)

    @app.exception_handler(StoreFailed)
    async def store_failed(request: Request, exc: StoreFailed) -> JSONResponse:
        log.error("store failed on %s %s: %s", request.method, request.url.path, exc)
        return JSONResponse(status_code=503, content={"detail": STORE_UNAVAILABLE})

    @app.middleware("http")
    async def guard(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        path = request.url.path
        if path.startswith("/api/") and not path.startswith("/api/v1/setup/"):
            response: Response = JSONResponse(status_code=503, content={"detail": SETUP_MODE})
        elif path.startswith("/api/v1/setup/") and (
            why := refusal(request.scope.get("client"), dict(request.headers), setup.port)
        ):
            log.warning("setup: refused %s %s: %s", request.method, path, why)
            response = JSONResponse(status_code=403, content={"detail": LOCAL_ONLY})
        else:
            response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response

    @app.get("/", include_in_schema=False)
    async def ui_page() -> Response:
        return Response(_ui_file("index.html"), media_type=UI_FILES["index.html"])

    @app.get("/ui/{name}", include_in_schema=False)
    async def ui_asset(name: str) -> Response:
        if name not in UI_FILES or name == "index.html":
            raise HTTPException(404, "not found")
        return Response(_ui_file(name), media_type=UI_FILES[name])

    @app.post("/api/v1/setup/claim")
    async def claim(request: Request) -> dict[str, Any]:
        _json_body(request)
        try:
            body = ClaimIn.model_validate_json(await request.body())
        except ValidationError as e:
            detail = [{k: x[k] for k in ("type", "loc", "msg") if k in x} for x in e.errors()]
            raise HTTPException(422, detail) from None
        token = setup.code.claim(body.code, body.name, setup.store)
        return {"name": body.name, "role": "operator", "token": token}

    @app.websocket("/api/v1/events")
    async def events(ws: WebSocket) -> None:
        await ws.close(code=CLOSE_TRY_AGAIN, reason=SETUP_MODE)

    return app


def announce(setup: SetupMode, hostname: str, station_file: str) -> str:
    """What setup mode prints on standard output: the address, the code, and the
    way in from another machine. Printed, never logged. Until the setup pages are
    in the web interface (decision 0094, stage 3), it also names the terminal
    wizard, which sets up the station today."""
    p = setup.port
    return (
        "Setup mode: no station file yet.\n"
        "  Setting up in the browser is not finished yet. Set up the station with the\n"
        f"  terminal wizard: python -m pyrsos.gateway.setup {station_file}\n"
        f"  Open http://127.0.0.1:{p}/ in a browser on this machine.\n"
        f"  Setup code: {setup.code.shown()}\n"
        "  From another machine, open an SSH tunnel and use the same address there:\n"
        f"    ssh -L {p}:127.0.0.1:{p} {hostname}\n"
        "  The code works once, in this run only.\n"
    )
