# SPDX-License-Identifier: AGPL-3.0-or-later
"""The gateway's REST API (spec 13.2; Guide 3; decision 0054; T5.5).

Every endpoint needs a bearer token, so an unauthenticated client gets nothing (G03),
but for the one that gives the page on this computer its own (decision 0145): asked by
the user the gateway runs as, over this computer's own address and not through a proxy.
The gateway listens on localhost unless the operator opens it to the local network
(network.py).
Roles: viewer reads state, user submits and reads messages, operator controls
sessions and reads station setup: the radio profiles and the devices found
(Guide 4.1; decision 0084), and asks for a tune of the radio's built-in tuner,
which names a frequency, never a PTT action (spec 13.2; decision 0090). No
endpoint exposes PTT or raw radio control.

A message submission must carry an ``Idempotency-Key`` header. The key is stored
with the message in one transaction before anything is queued; a repeated key
returns the existing message and never queues a second one (G01). Submissions
are rate-limited per client, and each client's open messages are capped.

Endpoints are ``async``, so they run on the event loop that also drives the
station runtime and never alongside it.

A station without a modem (decision 0089) has no runtime and no Pyrsos-IM
service: the radio, the station's state, setup and events are served; opening
or closing a session and submitting a message answer 503 with the stable error
``no_modem_configured``, listings of stations heard and sessions are empty, and
the message history stored earlier stays readable. That is a state of the
station file, apart from a configured modem that is unavailable for a while,
which the runtime reports itself.

A store that fails while the gateway runs (a full disk, an I/O error, a lock held
past the busy timeout) answers 503 with the stable error ``store_unavailable``,
and the failure is logged with the request it failed. A token cannot be checked
then either, so even an unauthenticated request gets the 503, and the event stream
closes with 1013 (try again later). A submission answered with it may already be
stored: the same Idempotency-Key sent again returns it and never queues a second
one (decision 0093).
"""

import asyncio
import contextlib
import logging
import math
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from importlib import resources
from typing import Annotated, Any, Literal, NamedTuple

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from pyrsos.apps.im.calling import CALLING
from pyrsos.apps.im.outbox import OutboxEntry
from pyrsos.codec.callsign import is_canonical
from pyrsos.codec.clock import Clock
from pyrsos.codec.constants import QSY_MAX_CANDIDATES
from pyrsos.gateway import ending
from pyrsos.gateway.api.apps import APP_FILES, add_app_routes
from pyrsos.gateway.api.auth import HERE, Client, Clients
from pyrsos.gateway.api.local import not_the_operator
from pyrsos.gateway.api.maps import add_map_routes
from pyrsos.gateway.appfile import FILE_MAX
from pyrsos.gateway.apps import Apps
from pyrsos.gateway.beacons import Beacons
from pyrsos.gateway.calls import Calls
from pyrsos.gateway.callsign import OwnCallsign
from pyrsos.gateway.config import GatewayConfig
from pyrsos.gateway.devices import DeviceRef
from pyrsos.gateway.events import Event, EventBus
from pyrsos.gateway.im import PYRSOS_IM, ImService
from pyrsos.gateway.levels import (
    Levels,
    NoCard,
    TransmitCheck,
)
from pyrsos.gateway.logs import LOGGER
from pyrsos.gateway.maps import Maps
from pyrsos.gateway.moves import Moves, is_narrow
from pyrsos.gateway.network import Network
from pyrsos.gateway.newer import Newer
from pyrsos.gateway.newer_apps import NewerApps
from pyrsos.gateway.radio.discovery import (
    Discovery,
    RadioCandidate,
    SerialPort,
    SoundCard,
    discover,
    supported,
)
from pyrsos.gateway.radio.profiles import RadioProfile, load_profiles
from pyrsos.gateway.sound.cards import card_title
from pyrsos.gateway.station_setup import InvalidChoice, check_locator
from pyrsos.gateway.store import Store, StoreFailed
from pyrsos.gateway.txcontrol import TxDenied
from pyrsos.transport.runtime import CallProgress, SessionsUnavailable, StationRuntime

WINDOW_MS = 60_000
LINK_STALE_S = 600  # a modem measurement older than this is reported as stale
AUTH_TIMEOUT_S = 10.0
CLOSE_UNAUTHORIZED = 4401  # no valid token in the first message
CLOSE_TOO_SLOW = 4008  # could not keep up: reconnect with "since"
CLOSE_TRY_AGAIN = 1013  # the store failed while checking the token
NO_MODEM = "no_modem_configured"
NOT_HERE = "not_this_computer"
NAME_TAKEN = "client_name_taken"
STORE_UNAVAILABLE = "store_unavailable"

log = logging.getLogger(LOGGER)


class Dial(NamedTuple):
    """Where the radio's dial is and where Pyrsos works (decision 0119)."""

    dial_hz: int | None  # None: not read yet
    works_on_hz: int | None  # None: the operator has not chosen a frequency
    paused: bool  # the dial or the mode is another, or no frequency was chosen
    paused_by_operator: bool = False  # (decision 0130)
    mode: str | None = None  # the radio's, by Hamlib's name; None: not read
    works_in: str | None = None  # its mode where Pyrsos works (decision 0132)
    mode_fits: bool = True  # it is one for the modem, as far as the radio can say
    narrow_only: bool = False  # the modem keeps to its narrow modes there
    session_hz: int | None = None  # where a session moved the station (decision 0133)


@dataclass
class Gateway:
    """What the API serves: one station."""

    config: GatewayConfig
    runtime: StationRuntime | None  # None: no modem configured (decision 0089)
    store: Store
    im: ImService | None
    version: str = "unknown"
    commit: str = "unknown"
    inhibited: Callable[[], str | None] = lambda: None
    # Whether nothing is sent because the operator has yet to confirm that his system is not
    # tested with a radio, and his confirmation (decision 0182).
    unconfirmed: Callable[[], bool] = lambda: False
    confirm_untested: Callable[[], None] = lambda: None
    find_devices: Callable[[], Discovery] = lambda: discover(load_profiles())
    events: EventBus = field(default_factory=EventBus)
    clock: Clock | None = None  # the runtime's when there is one
    radio_answers: Callable[[], bool | None] = lambda: None
    # Starts a tune on the radio's built-in tuner; None without one (decision 0090).
    # The second argument: although the channel is busy. Raises TxDenied when the
    # controller refuses it.
    tune: Callable[[int, bool], Awaitable[Any]] | None = None
    # The transmit controller's emergency stop and the operator's recovery
    # (decision 0096); None where no real radio is controlled.
    stop: Callable[[], Awaitable[None]] | None = None
    recover: Callable[[], Awaitable[str]] | None = None
    # Why the modem cannot be used now, such as a sound card in use; None: it can.
    modem_unavailable: Callable[[], str | None] = lambda: None
    # The station's sound card, where it is looked for; the card that seems to be it in
    # another USB port, and the operator's word that it is, False for any other card
    # (decision 0141).
    sound_card: Callable[[], DeviceRef | None] = lambda: None
    moved_card: Callable[[], SoundCard | None] = lambda: None
    use_card: Callable[[str], bool] | None = None
    # Where the gateway listens (decision 0146); None: on this computer, and nothing else.
    network: Network | None = None
    # Its callsign on the air (decision 0175); None: the page does not change it.
    own_callsign: OwnCallsign | None = None
    dial: Callable[[], Dial] = lambda: Dial(None, None, False)
    # The operator's choice: Pyrsos works on this frequency, or for None where the dial is
    # now; and whether the modem keeps to its narrow modes there. None without a modem on
    # a real radio.
    use_frequency: Callable[[int | None, bool], Awaitable[str]] | None = None
    # The operator has the radio brought back to where Pyrsos works (decision 0157). None
    # as for ``use_frequency``.
    go_back: Callable[[], Awaitable[str]] | None = None
    # The operator pauses the station, True, or lets it continue (decision 0130);
    # returns once no transmission is under way. None as for ``use_frequency``.
    pause: Callable[[bool], Awaitable[None]] | None = None
    # The sound card's levels (decision 0132), and the burst that tests them, which
    # returns whether it went out whole and raises TxDenied; its argument is a level to try
    # for that burst alone. None without a modem on a real radio.
    levels: Levels | None = None
    test_levels: Callable[[int | None], Awaitable[bool]] | None = None
    # Whether the busy detector hears something on the channel now, and whether the
    # station transmits, when what it hears says nothing.
    channel_busy: Callable[[], bool] = lambda: False
    transmitting: Callable[[], bool] = lambda: False
    # Sends a call the operator started although the channel is busy (decision 0130);
    # returns "ok" or why not. None without a modem on a real radio.
    send_anyway: Callable[[int], str] | None = None
    # Asks the peer of a session to move with this station to one of these frequencies
    # (decision 0133), and whether it may; "ok" or why not.
    move: Callable[[int, tuple[int, ...]], str] | None = None
    can_move: Callable[[int], bool] = lambda key: False
    moves: Moves | None = field(init=False, default=None)  # None: no QSY here
    calls: Calls | None = field(init=False, default=None)  # None without a modem
    beacons: Beacons | None = field(init=False, default=None)  # the same
    newer: Newer | None = None  # None: nothing to look for, as in the demo
    newer_apps: NewerApps | None = None  # the same for the apps (decision 0181)
    apps: Apps | None = None  # None: this gateway has none (decision 0168)
    maps: Maps | None = None  # for the apps (decision 0179)
    clients: Clients = field(init=False)
    _recent: dict[int, deque[int]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.clients = Clients(self.store)
        if self.runtime is not None:
            self.calls = Calls(self.runtime, self.store)
            if self.runtime.cfg.beacon is not None:
                self.beacons = Beacons(self.runtime, self.store)
            if self.runtime.cfg.qsy is not None:
                self.moves = Moves(self.runtime, self.store)

    def blocked(self) -> str | None:
        """Why nothing may be transmitted, or None."""
        return self.inhibited() or ("not_confirmed" if self.unconfirmed() else None)

    def answering(self) -> Calls:
        if self.calls is None:
            raise HTTPException(503, NO_MODEM)
        return self.calls

    def beaconing(self) -> Beacons:
        if self.beacons is None:
            raise HTTPException(503, NO_MODEM)
        return self.beacons

    def now(self) -> int:
        clock = self.runtime.clock if self.runtime is not None else self.clock
        if clock is None:
            raise ValueError("a gateway without a runtime needs its own clock")
        return clock.monotonic_ms()

    def modem(self) -> tuple[StationRuntime, ImService]:
        """The runtime and Pyrsos-IM; 503 no_modem_configured without a modem."""
        if self.runtime is None or self.im is None:
            raise HTTPException(503, NO_MODEM)
        return self.runtime, self.im


class MessageIn(BaseModel):
    to: str = Field(min_length=1, max_length=12)
    text: str = Field(min_length=1, max_length=4096)  # characters; bytes checked below


class TuneIn(BaseModel):
    """A frequency, never a PTT action (spec 13.2)."""

    model_config = ConfigDict(extra="forbid")
    frequency_hz: int = Field(gt=0, strict=True)  # the radio says what it can do
    anyway: bool = Field(default=False, strict=True)  # although the channel is busy


class LevelsIn(BaseModel):
    """Percent of what the card can do; a level left out stays as it is, and with "auto"
    the gateway finds the one the card hears at."""

    model_config = ConfigDict(extra="forbid")
    transmit: int | None = Field(default=None, ge=0, le=100, strict=True)
    receive: Annotated[int, Field(ge=0, le=100, strict=True)] | Literal["auto"] | None = None


class LevelTestIn(BaseModel):
    """``load_connected``: the operator states that an antenna or a dummy load is."""

    model_config = ConfigDict(extra="forbid")
    load_connected: bool = Field(strict=True)


class LevelCheckIn(LevelTestIn):
    """``answer``: the highest power of the last burst in watts, 0 for none
    (``TransmitCheck``); "again" sends that burst once more, and without one a new check
    starts."""

    answer: (
        Annotated[float, Field(ge=0, le=10_000, strict=True, allow_inf_nan=False)]
        | Literal["again"]
        | None
    ) = None


class UseCardIn(BaseModel):
    """The card as ``/api/v1/radio`` names it."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=200)


class UseFrequencyIn(BaseModel):
    """Without a frequency, the dial's. Without ``narrow_only``, a frequency that is given has the
    narrow signal on 30 m and the normal one elsewhere, and the dial's the normal one."""

    model_config = ConfigDict(extra="forbid")
    frequency_hz: int | None = Field(default=None, gt=0, strict=True)  # the radio may refuse
    narrow_only: bool | None = Field(default=None, strict=True)
    end_sessions: bool = Field(default=False, strict=True)


class MoveIn(BaseModel):
    """The dial frequencies the operator offers, best first; the peer picks one."""

    model_config = ConfigDict(extra="forbid")
    frequencies_hz: list[Annotated[int, Field(gt=0, le=0xFFFFFFFF, strict=True)]] = Field(
        min_length=1, max_length=QSY_MAX_CANDIDATES
    )


class PlaceIn(BaseModel):
    """Where the station is, as a Maidenhead locator; null: its beacons do not say."""

    model_config = ConfigDict(extra="forbid")
    locator: str | None = Field(max_length=10, strict=True)


class MoveAnswerIn(BaseModel):
    """The one of the asked frequencies the operator goes to; null: he stays."""

    model_config = ConfigDict(extra="forbid")
    frequency_hz: int | None = Field(gt=0, strict=True)


class MovesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    by_itself: bool = Field(strict=True)


class DailyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    daily: bool = Field(strict=True)


class BeaconIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: bool = Field(strict=True)


class CallsIn(BaseModel):
    """What is left out stays as it is."""

    model_config = ConfigDict(extra="forbid")
    automatic: bool | None = Field(default=None, strict=True)
    ring: bool | None = Field(default=None, strict=True)


class CallsignIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prefix: str = Field(max_length=12)
    suffix: str = Field(max_length=12)


def _another_station(gw: Gateway, callsign: str) -> None:
    """Refuses what is no callsign, and the station's own, which nobody else answers."""
    if not is_canonical(callsign):
        raise HTTPException(422, "not a valid callsign")
    if callsign == gw.config.callsign:
        raise HTTPException(422, "this is the callsign of your own station")


def _call(progress: CallProgress | None) -> dict[str, Any] | None:
    if progress is None:
        return None
    return {
        "try": progress.attempt,
        "tries": progress.attempts,
        "left_s": math.ceil(progress.left_ms / 1000),
        "waits": progress.waits,
    }


ClientName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class ClientIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: ClientName
    role: Literal["viewer", "user", "operator"]


class NetworkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    open: bool = Field(strict=True)


class RevokeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: ClientName


class SessionIn(BaseModel):
    peer: str = Field(min_length=1, max_length=12)


def _profile(p: RadioProfile) -> dict[str, Any]:
    return {
        "id": p.id,
        "name": p.name,
        "hamlib_model": p.hamlib_model,
        "ptt": p.ptt,
        "serial_speed": p.serial_speed,
        "turnaround_ms": p.turnaround_ms,
        "duty_fraction": p.duty_fraction,
        "checklist": list(p.checklist),
        "verified_by": list(p.verified_by),
        "usb": None if p.usb is None else f"{p.usb.vendor}:{p.usb.product}",
        "audio_name": p.audio_name,
    }


def _port(p: SerialPort) -> dict[str, Any]:
    return {
        "id": p.id,
        "name": p.name,
        "device": p.device,
        "stable": p.stable,
        "interface": p.interface,
        "usb": f"{p.usb.vendor}:{p.usb.product}",
        "usb_path": p.usb.path,
        "product": p.usb.product_name,
    }


def _card(c: SoundCard) -> dict[str, Any]:
    return {
        "id": c.id,
        "name": c.name,
        "number": c.number,
        "capture": c.capture,
        "playback": c.playback,
        "usb": f"{c.usb.vendor}:{c.usb.product}",
        "product": c.usb.product_name,
    }


def _candidate(r: RadioCandidate) -> dict[str, Any]:
    return {
        "usb_path": r.usb.path,
        "serial": [p.id for p in r.serial],
        "audio": None if r.audio is None else r.audio.id,
        "models": list(r.models),
    }


def _uid(uid: int) -> str:
    return f"{uid:016x}"


def _outbound(e: OutboxEntry) -> dict[str, Any]:
    return {
        "id": e.id,
        "uid": _uid(e.message.uid),
        "to": e.peer,
        "text": e.message.text,
        "created": e.message.created,
        "state": e.state.value,
        "reason": e.reason,
    }


# The web interface (T5.7): the files shipped with the package, no others.
UI_FILES = {
    "index.html": "text/html; charset=utf-8",
    "app.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "apps.js": "text/javascript; charset=utf-8",
    "language.js": "text/javascript; charset=utf-8",
    "text-el.js": "text/javascript; charset=utf-8",
    "text-es.js": "text/javascript; charset=utf-8",
    **{
        f"{font}.woff2": "font/woff2"
        for font in (
            *(f"plex-sans-{part}-{w}" for part in ("latin", "greek") for w in (400, 500, 600)),
            *(f"plex-mono-latin-{w}" for w in (400, 500)),
            *(f"source-serif-{part}-400" for part in ("latin", "greek")),
        )
    },
}
# Only this gateway's own files and connections, no plugins, no third-party anything (decision
# 0059). Frames are the gateway's too: an app's box can be moved to no other address (0168).
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; "
        "connect-src 'self'; frame-src 'self'; base-uri 'none'; form-action 'self'; "
        "frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cache-Control": "no-store",
}


PAGE_DEFAULT = 200  # messages per page of each list (decision 0081)
PAGE_MAX = 1_000
CURSOR_MAX = 2**63 - 1  # the largest store ID SQLite can hold (decision 0083)
MAX_BODY = 65_536  # bytes of any request body; a message is at most 4,096 (decision 0071)


class BodyLimit:
    """Refuses a request body over MAX_BODY with 413 before anything parses it, and
    before authentication, so no client can make the gateway read or parse an
    arbitrarily large body (decision 0071). The file of an app may be larger (decision
    0168). The server holds a message on the event
    stream to the same size."""

    def __init__(self, app: Any, limit: int = MAX_BODY) -> None:
        self.app, self.limit = app, limit

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = FILE_MAX if scope["path"] == APP_FILES else self.limit
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > limit):
            await _refuse(send)
            return
        seen, refused = 0, False

        async def limited() -> Any:
            nonlocal seen, refused
            message = await receive()
            if message["type"] == "http.request" and not refused:
                seen += len(message.get("body", b""))
                if seen > limit:  # answer now, and tell the app the client left
                    refused = True
                    await _refuse(send)
                    return {"type": "http.disconnect"}
            return message

        async def guarded(message: Any) -> None:
            if not refused:  # once refused, nothing the app says reaches the client
                await send(message)

        await self.app(scope, limited, guarded)


async def _refuse(send: Any) -> None:
    body = b'{"detail":"request body too large"}'
    headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
    await send({"type": "http.response.start", "status": 413, "headers": headers})
    await send({"type": "http.response.body", "body": body})


def _on(on: bool) -> str:
    return "on" if on else "off"


def _ui_file(name: str) -> bytes:
    return resources.files("pyrsos.gateway.ui").joinpath(name).read_bytes()


def create_app(gw: Gateway) -> FastAPI:
    app = FastAPI(title="Pyrsos gateway", version=gw.version, openapi_url=None)
    app.add_middleware(BodyLimit)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        """422 with what was wrong and where, never echoing the input: an input that
        cannot be valid, such as a lone UTF-16 surrogate, cannot be encoded back
        either, and the error itself would become a 500 (decision 0081)."""
        detail = [{k: e[k] for k in ("type", "loc", "msg") if k in e} for e in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": detail})

    @app.exception_handler(StoreFailed)
    async def store_failed(request: Request, exc: StoreFailed) -> JSONResponse:
        """503 store_unavailable, never a bare 500; what failed goes to the log, not
        to the client (decision 0093)."""
        log.error("store failed on %s %s: %s", request.method, request.url.path, exc)
        return JSONResponse(status_code=503, content={"detail": STORE_UNAVAILABLE})

    @app.middleware("http")
    async def security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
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
        # A font never changes under its name, and would flicker if it came anew each time.
        keep = {"Cache-Control": "max-age=604800"} if name.endswith(".woff2") else None
        return Response(_ui_file(name), media_type=UI_FILES[name], headers=keep)

    async def client(authorization: Annotated[str | None, Header()] = None) -> Client:
        scheme, _, token = (authorization or "").partition(" ")
        found = gw.clients.known(token) if scheme.lower() == "bearer" else None
        if found is None:
            raise HTTPException(
                401, "a valid bearer token is required", {"WWW-Authenticate": "Bearer"}
            )
        return found

    def role(needed: str) -> Callable[[Client], Awaitable[Client]]:
        async def check(c: Annotated[Client, Depends(client)]) -> Client:
            if not c.may(needed):
                raise HTTPException(403, f"needs the {needed} role")
            return c

        return check

    Viewer = Annotated[Client, Depends(role("viewer"))]
    User = Annotated[Client, Depends(role("user"))]
    Operator = Annotated[Client, Depends(role("operator"))]

    @app.post("/api/v1/local")
    async def local(request: Request) -> dict[str, str]:
        """The token of the page on this computer (decision 0145)."""
        caller, port = request.scope["client"], request.scope["server"][1]
        why = not_the_operator(caller, dict(request.headers), port, request.url.scheme)
        if why is not None:
            log.debug("no sign-in without a token: %s", why)
            raise HTTPException(403, NOT_HERE)
        return {"token": gw.clients.here()}

    def open_sessions() -> int:
        sessions = () if gw.runtime is None else gw.runtime.sessions.values()
        return sum(s.state.phase.value != "closed" for s in sessions)

    @app.get("/api/v1/clients")
    async def clients(c: Operator) -> dict[str, Any]:
        """The devices with a token of their own, when it was made and last used, and how
        they reach the gateway."""
        times = gw.store.client_times()
        return {
            "network": None if gw.network is None else gw.network.view(),
            "clients": [
                {"name": o.name, "role": o.role, "made": times[o.name][0], "used": times[o.name][1]}
                for o in gw.clients.others()
            ],
        }

    @app.post("/api/v1/clients", status_code=201)
    async def add_client(body: ClientIn, c: Operator) -> dict[str, str]:
        """A token for another device; it is in this answer and nowhere else."""
        token = gw.clients.issue(body.name, body.role)
        if token is None:
            raise HTTPException(409, NAME_TAKEN)
        log.info("token made for %r (%s) by %r", body.name, body.role, c.name)
        return {"token": token}

    @app.post("/api/v1/network", status_code=202)
    async def network(body: NetworkIn, c: Operator) -> None:
        """Opens the gateway to the local network, or closes it to all but this computer.
        It then listens anew, so every connection ends and is made again."""
        if gw.network is None or gw.network.by_file:
            raise HTTPException(409, "the page cannot change where this gateway listens")
        log.info("%s the local network by %r", "opened to" if body.open else "closed to", c.name)
        gw.network.choose(body.open)

    @app.post("/api/v1/clients/revoke", status_code=204)
    async def revoke_client(body: RevokeIn, c: Operator) -> None:
        if not gw.clients.revoke(body.name):
            raise HTTPException(404, "no client of that name has a token")
        log.info("token of %r revoked by %r", body.name, c.name)

    @app.get("/api/v1/callsign")
    async def callsign(c: Viewer) -> dict[str, str]:
        if gw.own_callsign is None:
            raise HTTPException(404, "the page cannot change this station's callsign")
        return gw.own_callsign.view()

    @app.post("/api/v1/callsign", status_code=202)
    async def choose_callsign(body: CallsignIn, c: Operator) -> None:
        """Another prefix or suffix (decision 0175). It is another station on the air, so this
        one ends and starts anew; every connection to the gateway is made again."""
        if gw.own_callsign is None:
            raise HTTPException(404, "the page cannot change this station's callsign")
        try:
            prefix, suffix = gw.own_callsign.check(body.prefix, body.suffix)
        except InvalidChoice:
            raise HTTPException(422, "not_a_callsign") from None
        if open_sessions():
            raise HTTPException(409, "session_open")
        log.info("prefix %r and suffix %r chosen by %r", prefix, suffix, c.name)
        gw.own_callsign.choose(prefix, suffix)

    @app.get("/api/v1/status")
    async def status(c: Viewer) -> dict[str, Any]:
        rt = gw.runtime
        return {
            "callsign": gw.config.callsign,
            "version": gw.version,
            "commit": gw.commit,
            "transmit": gw.blocked() or "ok",
            "unconfirmed": gw.unconfirmed(),
            "modem": rt is not None,
            "modem_unavailable": None if rt is None else gw.modem_unavailable(),
            "paused": gw.dial().paused or gw.dial().paused_by_operator,
            "paused_by_operator": gw.dial().paused_by_operator,
            "channel_busy": gw.channel_busy() and not gw.transmitting(),
            "transmitting": gw.transmitting(),
            "radio": gw.config.radio.kind,  # "sim" in the demo, "rigctld" on a real radio
            "sessions": open_sessions(),
            "you": {"name": c.name, "role": c.role, "here": c.name == HERE},
            "can_end": c.name == HERE and ending.from_the_page(),
        }

    @app.post("/api/v1/end", status_code=202)
    async def end(c: Operator) -> dict[str, str]:
        """Ends a gateway that an icon started (decision 0165): from its own computer only,
        where it can be started again."""
        if c.name != HERE or not ending.from_the_page():
            raise HTTPException(403, NOT_HERE)
        log.info("ended on the page")
        ending.end_soon()
        return {"state": "ending"}

    def newer() -> Newer:
        if gw.newer is None:
            raise HTTPException(404, "this gateway looks for no newer version")
        return gw.newer

    @app.get("/api/v1/newer")
    async def newer_version(c: Operator) -> dict[str, Any]:
        """Whether there is a newer Pyrsos, as far as is known; the look of the day takes
        place here, unless the operator has turned it off (decision 0149)."""
        await newer().look_if_due()
        if gw.newer_apps is not None:
            await gw.newer_apps.look_if_due()
        return newer().view()

    @app.post("/api/v1/newer")
    async def look_for_newer(c: Operator) -> dict[str, Any]:
        await newer().look()
        if gw.newer_apps is not None:
            await gw.newer_apps.look()
        return newer().view()

    @app.post("/api/v1/newer/daily")
    async def look_daily(body: DailyIn, c: Operator) -> dict[str, Any]:
        newer().look_daily(body.daily)
        log.info("%s turns the daily look for a newer version %s", c.name, _on(body.daily))
        return newer().view()

    @app.get("/api/v1/radio")
    async def radio(c: Viewer) -> dict[str, Any]:
        """The radio as the station file sets it up, and as it is now: what the
        page's Status shows (decision 0094)."""
        r = gw.config.radio
        card, moved = gw.sound_card(), gw.moved_card()
        return {
            "kind": r.kind,
            "model": r.model,
            "name": None if r.profile is None else r.profile.name,
            "hamlib_model": r.hamlib_model,
            "verified": None if r.profile is None else r.profile.verified,
            "verified_by": [] if r.profile is None else list(r.profile.verified_by),
            "port": None if r.serial is None else (r.serial.name or r.serial.id),
            "serial_speed": r.serial_speed,
            "ptt": r.ptt,
            "audio": None if card is None else card_title(card),
            "audio_moved": None if moved is None else _card(moved),
            "answers": gw.radio_answers(),
            "transmit": gw.blocked() or "ok",
            "tuner": "none" if gw.tune is None else "builtin",
            "tune_w": None if r.profile is None else r.profile.tune_w,
            **gw.dial()._asdict(),
        }

    @app.post("/api/v1/radio/tune", status_code=202)
    async def tune(body: TuneIn, c: Operator) -> dict[str, Any]:
        """Starts the radio's built-in tuner on the frequency given, which on a station with a
        modem is the one it works on, or 409 ``other_frequency`` (spec 13.2): under the
        transmit controller like any transmission. A session waits meanwhile and
        goes on after it (decision 0130). The answer comes when the tune starts or is
        refused; the radio ends it, and the outcome comes as an event (decision
        0090)."""
        if gw.tune is None:
            raise HTTPException(409, "no_tuner")
        try:
            await gw.tune(body.frequency_hz, body.anyway)
        except TxDenied as e:
            raise HTTPException(409, e.reason) from None
        return {"frequency_hz": body.frequency_hz, "state": "tuning"}

    @app.post("/api/v1/radio/stop")
    async def stop(c: User) -> dict[str, Any]:
        """Stops any transmission at once and inhibits transmitting until an
        operator recovers it: the controller's emergency stop (decision 0096)."""
        if gw.stop is None:
            raise HTTPException(409, "no_radio")
        await gw.stop()
        log.warning("transmission stopped by %s", c.name)
        gw.events.publish("radio.stopped", {"by": c.name})
        return {"transmit": gw.blocked() or "ok"}

    @app.post("/api/v1/radio/recover")
    async def recover(c: Operator) -> dict[str, Any]:
        """Lifts the transmit inhibit once PTT is released again and read back
        released, with the radio healthy; refused with why otherwise (decision
        0096)."""
        if gw.recover is None:
            raise HTTPException(409, "no_radio")
        reason = gw.inhibited()
        result = await gw.recover()
        if result == "ok":
            log.info("transmit inhibit %s cleared by %s", reason, c.name)
            gw.events.publish("radio.inhibit_cleared", {"reason": reason, "by": c.name})
            return {"transmit": "ok", "cleared": reason}
        now = gw.inhibited()
        log.warning("recovery by %s refused: %s (inhibit %s)", c.name, result, now)
        gw.events.publish(
            "radio.recovery_refused", {"reason": now, "refusal": result, "by": c.name}
        )
        raise HTTPException(409, result)

    @app.post("/api/v1/radio/confirm-untested")
    async def confirm_untested(c: Operator) -> dict[str, Any]:
        """The operator knows that Pyrsos is not tested with a radio on this system, and
        allows it to transmit (decision 0182). Asked once."""
        if gw.unconfirmed():
            gw.confirm_untested()
            log.warning("transmitting on a system that is not tested is allowed by %s", c.name)
            gw.events.publish("radio.transmit", {"state": gw.blocked() or "ok"})
        return {"transmit": gw.blocked() or "ok"}

    async def paused(wanted: bool, c: Client) -> dict[str, Any]:
        gw.modem()  # without one the station sends nothing by itself
        if gw.pause is None:
            raise HTTPException(409, "no_radio")
        await gw.pause(wanted)
        log.info("%s by %s", "paused" if wanted else "continued", c.name)
        return {
            "paused_by_operator": gw.dial().paused_by_operator,
            "transmit": gw.blocked() or "ok",
        }

    @app.post("/api/v1/radio/pause")
    async def pause(c: Operator) -> dict[str, Any]:
        """The station sends nothing by itself until ``continue``: the operator
        changes the antenna, say. The answer comes when the transmission under way is
        over and PTT was read back. Sessions wait (decision 0130)."""
        return await paused(True, c)

    @app.post("/api/v1/radio/continue")
    async def go_on(c: Operator) -> dict[str, Any]:
        """Ends the operator's pause."""
        return await paused(False, c)

    def levels() -> Levels:
        if gw.levels is None:
            raise HTTPException(503 if gw.runtime is None else 409, "no_sound_card")
        return gw.levels

    @app.get("/api/v1/levels")
    async def read_levels(c: User) -> dict[str, Any]:
        """The sound card's levels in percent, and how loud it hears (decision 0132)."""
        return levels().view()

    @app.post("/api/v1/levels")
    async def set_levels(body: LevelsIn, c: Operator) -> dict[str, Any]:
        """Sets one level or both; they are kept, and set again each time the card is
        opened."""
        held = levels()
        try:
            await held.change(body.transmit, body.receive)
        except NoCard:
            raise HTTPException(409, "no_sound_card") from None
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        return held.view()

    @app.post("/api/v1/levels/test")
    async def test_levels(body: LevelTestIn, c: Operator) -> dict[str, Any]:
        """One burst of the modem at the level set; the answer comes when it is over."""
        return {"sent": await test_burst(body, c, None)}

    async def test_burst(body: LevelTestIn, c: Client, transmit: int | None) -> bool:
        levels()
        if gw.test_levels is None:
            raise HTTPException(409, "no_radio")
        if not body.load_connected:
            raise HTTPException(422, "load_connected")
        log.info("%s sends a test burst for the levels", c.name)
        try:
            return await gw.test_levels(transmit)
        except NoCard:
            raise HTTPException(409, "no_sound_card") from None
        except TxDenied as e:
            raise HTTPException(409, e.reason) from None

    @app.post("/api/v1/levels/check")
    async def check_transmit(body: LevelCheckIn, c: Operator) -> dict[str, Any]:
        """The next step of the transmit level's check: the answer to the last burst, then
        the next burst, until the level is found and kept (decision 0132)."""
        held = levels()
        if body.answer is None:
            held.check = TransmitCheck(held.loudness)
        elif held.check is None:
            raise HTTPException(409, "no_check")
        elif body.answer != "again":
            held.check.answer(body.answer)
        check, sent = held.check, None
        if check.state == "asking":
            sent = await test_burst(body, c, check.level)
        else:
            held.check = None
        if check.state == "done":
            try:
                await held.change(transmit=check.level)
            except NoCard:
                raise HTTPException(409, "no_sound_card") from None
        return {
            "state": check.state,
            "first": check.first,
            "sent": sent,
            "level": check.level,
            "power_w": check.watts,
            "loudest": check.loudest,
        }

    @app.post("/api/v1/radio/use-card")
    async def use_card(body: UseCardIn, c: Operator) -> dict[str, Any]:
        """The station's sound card is in another USB port, and the operator says that
        the card found there is it (decision 0141). The modem opens it at once, and an
        event says when it is ready."""
        if gw.use_card is None or not gw.use_card(body.id):
            raise HTTPException(409, "card_not_there")
        log.info("%s says that the station's sound card is at %s now", c.name, body.id)
        return {"id": body.id}

    @app.post("/api/v1/radio/use-frequency")
    async def use_frequency(body: UseFrequencyIn, c: Operator) -> dict[str, Any]:
        """Pyrsos works from now on on the frequency given, to which the radio's dial is
        set, or else where the dial is: the operator's choice (decision 0119). A session
        does not come along, so with one open on another frequency the choice must say
        that it ends. The radio's mode for the modem is set as well, and read back
        (decision 0132)."""
        rt, _ = gw.modem()
        if gw.use_frequency is None:
            raise HTTPException(409, "no_radio")
        dial = gw.dial()
        left = [key for key, s in rt.sessions.items() if s.state.phase.value != "closed"]
        here_hz = dial.works_on_hz if dial.session_hz is None else dial.session_hz
        if (body.frequency_hz or dial.dial_hz) == here_hz and not rt.moving:
            left = []  # the station stays where it is
        if left and not body.end_sessions:
            raise HTTPException(409, "session_active")
        narrow = body.narrow_only
        if narrow is None:
            narrow = body.frequency_hz is not None and is_narrow(body.frequency_hz)
        result = await gw.use_frequency(body.frequency_hz, narrow)
        if result != "ok":
            raise HTTPException(409, result)
        for key in left:
            rt.leave(key)  # its peer is on the other frequency (decision 0128)
        dial = gw.dial()
        log.info("%s chose %s Hz", c.name, dial.works_on_hz)
        return {
            "works_on_hz": dial.works_on_hz,
            "mode": dial.mode,
            "mode_fits": dial.mode_fits,
            "narrow_only": dial.narrow_only,
            "sessions_ended": len(left),
        }

    @app.post("/api/v1/radio/back")
    async def back(c: Operator) -> dict[str, Any]:
        """The radio's dial and mode are set to where Pyrsos works, after somebody turned
        the dial: an open session goes on (decision 0157)."""
        gw.modem()
        if gw.go_back is None:
            raise HTTPException(409, "no_radio")
        result = await gw.go_back()
        if result != "ok":
            raise HTTPException(409, result)
        dial = gw.dial()
        log.info("%s brought the radio back to %s Hz", c.name, dial.dial_hz)
        return {"dial_hz": dial.dial_hz, "mode": dial.mode, "paused": dial.paused}

    @app.get("/api/v1/im/frequencies")
    async def im_frequencies(c: Viewer) -> list[dict[str, Any]]:
        """Where Pyrsos-IM proposes to meet, one frequency for each band."""
        return [f._asdict() for f in CALLING]

    @app.get("/api/v1/radio/profiles")
    async def radio_profiles(c: Operator) -> list[dict[str, Any]]:
        """The radio profiles shipped with the gateway (Guide 4.1)."""
        return [_profile(p) for p in sorted(load_profiles().values(), key=lambda p: p.name)]

    @app.get("/api/v1/radio/devices")
    async def radio_devices(c: Operator) -> dict[str, Any]:
        """The USB serial ports and sound cards present, and the radios they make,
        each with the profiles its USB identity suggests. On Linux and
        Windows; elsewhere ``supported`` is false and the lists are empty."""
        found = gw.find_devices()
        return {
            "supported": supported(),
            "serial": [_port(p) for p in found.serial],
            "audio": [_card(a) for a in found.audio],
            "radios": [_candidate(r) for r in found.radios],
        }

    @app.get("/api/v1/stations")
    async def stations(c: Viewer) -> list[dict[str, Any]]:
        """Every station heard within retention, recent or stale (decision 0068).
        Ages are in seconds at the moment of the answer; heard and two-way
        contact are reported apart, and a modem measurement older than
        LINK_STALE_S says so instead of passing for the link now."""
        rt = gw.runtime
        if rt is None:
            return []  # nothing is heard without a modem
        now = rt.now()
        utc = rt.clock.utc_s()
        table = rt.presence
        out = []
        for call in table.known(now):
            heard = table.last_heard(call)
            exchanged = table.last_exchanged(call)
            report = rt.link_report(call)
            link = None
            if report is not None:
                age = (now - report[0]) // 1000
                link = {
                    "snr_db": None if report[1] is None else round(report[1], 1),
                    "mode": report[2],
                    "age_s": age,
                    "stale": age > LINK_STALE_S,
                    "source": "modem",
                }
            heard_age = None if heard is None else (now - heard) // 1000
            out.append(
                {
                    "callsign": call,
                    "presence": table.presence(call, now).value,
                    "heard_age_s": heard_age,
                    "heard_utc": None if utc is None or heard_age is None else utc - heard_age,
                    "two_way_age_s": None if exchanged is None else (now - exchanged) // 1000,
                    "reachable": table.reachable(call, now),
                    "locator": table.locator(call),
                    "link": link,
                }
            )
        return out

    @app.get("/api/v1/beacon")
    async def beacon(c: Viewer) -> dict[str, Any]:
        """Whether this station sends beacons, whether one waits for the channel or for
        the station to go on, and in how many seconds the next is planned."""
        return gw.beaconing().view()

    @app.post("/api/v1/beacon")
    async def choose_beacons(body: BeaconIn, c: Operator) -> dict[str, Any]:
        beacons = gw.beaconing()
        if beacons.view()["on"] != body.on:
            beacons.choose(body.on)
            log.info("%s turns the station's beacons %s", c.name, _on(body.on))
        return beacons.view()

    @app.post("/api/v1/beacon/place")
    async def say_place(body: PlaceIn, c: Operator) -> dict[str, Any]:
        beacons = gw.beaconing()
        try:
            locator = check_locator(body.locator or "")
        except InvalidChoice:
            raise HTTPException(422, "not_a_locator") from None
        if beacons.view()["locator"] != locator:
            beacons.say_place(locator)
            log.info("%s sets the station's locator: %s", c.name, locator or "none")
        return beacons.view()

    @app.get("/api/v1/sessions")
    async def sessions(c: Viewer) -> list[dict[str, Any]]:
        runtime = gw.runtime
        if runtime is None:
            return []
        return [
            {
                "id": s.key,
                "peer": s.peer,
                "state": s.state.phase.value,
                "responder": s.responder,
                "can_move": gw.can_move(s.key),
                "asked_hz": [] if gw.moves is None else gw.moves.asked_hz(s.key),
                "call": _call(runtime.calling(s.key)),
            }
            for s in runtime.sessions.values()
        ]

    @app.post("/api/v1/sessions", status_code=201)
    async def connect(body: SessionIn, c: Operator, response: Response) -> dict[str, Any]:
        runtime, _ = gw.modem()
        _another_station(gw, body.peer)
        for s in runtime.sessions.values():  # a repeated request: the session it opened
            if s.peer == body.peer and s.state.phase.value != "closed" and not s.responder:
                response.status_code = 200
                return {"id": s.key, "peer": body.peer, "state": s.state.phase.value}
        try:
            key = runtime.connect(body.peer, (PYRSOS_IM,))
        except SessionsUnavailable as e:
            raise HTTPException(
                503, str(e), {"Retry-After": str(max(1, e.retry_after_s))}
            ) from None
        return {"id": key, "peer": body.peer, "state": runtime.sessions[key].state.phase.value}

    @app.delete("/api/v1/sessions/{key}", status_code=204)
    async def disconnect(key: int, c: Operator) -> None:
        runtime, _ = gw.modem()
        if key not in runtime.sessions:
            raise HTTPException(404, "no such session")
        gw.answering().end(key)

    @app.post("/api/v1/sessions/{key}/accept", status_code=202)
    async def accept(key: int, c: Operator) -> dict[str, Any]:
        """The operator answers the call that session ``key`` is (decision 0139). To
        decline it, he deletes the session."""
        runtime, _ = gw.modem()
        if key not in runtime.sessions:
            raise HTTPException(404, "no such session")
        if not gw.answering().waits(key):
            raise HTTPException(409, "not_waiting")
        if gw.dial().paused or gw.dial().paused_by_operator:
            raise HTTPException(409, "paused")
        gw.answering().accept(key)
        session = runtime.sessions[key]
        log.info("%s answers the call from %s", c.name, session.peer)
        return {"id": key, "peer": session.peer, "state": session.state.phase.value}

    @app.get("/api/v1/calls")
    async def calls(c: Viewer) -> dict[str, Any]:
        """How calls are answered, and the missed ones, newest first."""
        answering = gw.answering()
        return {
            "automatic": answering.automatic,
            "ring": answering.ring,
            "missed": [m._asdict() for m in answering.missed()],
        }

    @app.post("/api/v1/calls")
    async def answer_calls(body: CallsIn, c: Operator) -> dict[str, Any]:
        answering = gw.answering()
        before = answering.automatic
        answering.choose(body.automatic, body.ring)
        if answering.automatic != before:
            how = "by itself" if answering.automatic else "when the operator accepts them"
            log.info("%s: the station answers calls %s", c.name, how)
        return {"automatic": answering.automatic, "ring": answering.ring}

    @app.delete("/api/v1/calls/missed/{peer:path}", status_code=204)
    async def dismiss(peer: str, c: Operator) -> None:
        if not gw.answering().dismiss(peer):
            raise HTTPException(404, "no missed call from this station")

    @app.post("/api/v1/sessions/{key}/send-anyway", status_code=202)
    async def send_anyway(key: int, c: Operator) -> dict[str, Any]:
        """The call this station makes in session ``key`` goes out although the busy
        detector says busy: once, not its repeats (decision 0130)."""
        runtime, _ = gw.modem()
        if key not in runtime.sessions:
            raise HTTPException(404, "no such session")
        if gw.send_anyway is None:
            raise HTTPException(409, "no_radio")
        result = gw.send_anyway(key)
        if result != "ok":
            raise HTTPException(409, result)
        log.info("%s sends the call to %s although busy", c.name, runtime.sessions[key].peer)
        return {"id": key, "state": "sending"}

    @app.post("/api/v1/sessions/{key}/move", status_code=202)
    async def move(key: int, body: MoveIn, c: Operator) -> dict[str, Any]:
        """Asks the peer of session ``key`` to move with this station (spec 12, decision
        0133). What becomes of it follows in the events: ``session.qsy_moved`` or why
        not."""
        runtime, _ = gw.modem()
        if key not in runtime.sessions:
            raise HTTPException(404, "no such session")
        if gw.move is None:
            raise HTTPException(409, "no_radio")
        result = gw.move(key, tuple(body.frequencies_hz))
        if result != "ok":
            raise HTTPException(409, result)
        log.info(
            "%s asks %s to move to %s Hz",
            c.name,
            runtime.sessions[key].peer,
            " or ".join(map(str, body.frequencies_hz)),
        )
        return {"id": key, "state": "moving"}

    @app.post("/api/v1/sessions/{key}/move-answer", status_code=202)
    async def answer_move(key: int, body: MoveAnswerIn, c: Operator) -> dict[str, Any]:
        """The operator goes along with the QSY that the peer of session ``key`` asks for,
        or stays (decision 0170)."""
        runtime, _ = gw.modem()
        if key not in runtime.sessions:
            raise HTTPException(404, "no such session")
        dial = gw.dial()
        if body.frequency_hz is not None and (dial.paused or dial.paused_by_operator):
            raise HTTPException(409, "paused")
        if gw.moves is None or not gw.moves.answer(key, body.frequency_hz):
            raise HTTPException(409, "not_asked")
        where = "stays" if body.frequency_hz is None else f"goes to {body.frequency_hz} Hz"
        log.info("%s %s: %s asked", c.name, where, runtime.sessions[key].peer)
        return {"id": key, "frequency_hz": body.frequency_hz}

    @app.get("/api/v1/moves")
    async def moves(c: Viewer) -> dict[str, Any]:
        """Whether the station has QSY, and goes along by itself inside its band."""
        there = gw.moves
        return {"available": there is not None, "by_itself": there is not None and there.by_itself}

    @app.post("/api/v1/moves")
    async def choose_moves(body: MovesIn, c: Operator) -> dict[str, Any]:
        if gw.moves is None:
            raise HTTPException(409, "no_qsy")
        gw.moves.choose(body.by_itself)
        how = "by itself inside its band" if body.by_itself else "when the operator says so"
        log.info("%s: the station goes along with a QSY %s", c.name, how)
        return {"available": True, "by_itself": gw.moves.by_itself}

    @app.get("/api/v1/messages")
    async def messages(
        c: User,
        limit: Annotated[int, Query(ge=1, le=PAGE_MAX)] = PAGE_DEFAULT,
        inbox_before: Annotated[int | None, Query(ge=1, le=CURSOR_MAX)] = None,
        outbox_before: Annotated[int | None, Query(ge=1, le=CURSOR_MAX)] = None,
    ) -> dict[str, Any]:
        """One page of each list (decision 0081): the newest ``limit`` messages by
        store ID, or those older than ``inbox_before`` / ``outbox_before``. ``next``
        gives the cursor for the following page of each, null at the end of its
        history. Pages follow arrival order (the ID); within a page the lists keep
        their usual order, and the display order (created time, spec 10.4) is the
        client's to apply. Paging never changes what is stored."""
        inbox = gw.store.inbox_page(inbox_before, limit + 1)
        outbox = gw.store.outbox_page(outbox_before, limit + 1)
        more_in, more_out = len(inbox) > limit, len(outbox) > limit
        inbox, outbox = inbox[:limit], outbox[:limit]
        inbox.sort(key=lambda r: (r[2].created, r[0]))
        return {
            "outbox": [_outbound(e) for e in sorted(outbox, key=lambda e: e.id)],
            "inbox": [
                {
                    "id": i,
                    "uid": _uid(m.uid),
                    "from": peer,
                    "text": m.text,
                    "created": m.created,
                    "arrived": arrived,
                }
                for i, peer, m, arrived in inbox
            ],
            "next": {
                "inbox": min(r[0] for r in inbox) if more_in else None,
                "outbox": min(e.id for e in outbox) if more_out else None,
            },
        }

    @app.post("/api/v1/messages", status_code=202)
    async def submit(
        body: MessageIn,
        c: User,
        response: Response,
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        _, im = gw.modem()  # nothing is queued for a modem that does not exist
        if not idempotency_key or len(idempotency_key) > 128:
            raise HTTPException(400, "an Idempotency-Key header of 1 to 128 characters is required")
        _another_station(gw, body.to)
        if len(body.text.encode("utf-8")) > 4096:
            raise HTTPException(422, "text longer than 4096 bytes")
        existing = gw.store.outbox_by_key(c.id, idempotency_key)
        if existing is not None:  # a retry: its state, before any limit (decision 0071)
            entry = gw.store.outbox_entry(existing)
            if (entry.peer, entry.message.text) != (body.to, body.text):
                raise HTTPException(409, "this Idempotency-Key was used for a different message")
            response.status_code = 200
            return _outbound(entry)
        _rate_limit(gw, c)
        if gw.store.outbox_open_count(c.id) >= gw.config.api.max_queued:
            raise HTTPException(
                429, "too many messages waiting for this client", {"Retry-After": "60"}
            )
        entry, new = im.outbox.submit_once(c.id, idempotency_key, body.to, body.text)
        if not new and (entry.peer, entry.message.text) != (body.to, body.text):
            raise HTTPException(409, "this Idempotency-Key was used for a different message")
        if not new:
            response.status_code = 200  # the same submission again: its current state
        return _outbound(gw.store.outbox_entry(entry.id))

    add_app_routes(
        app, lambda: gw.apps, lambda: gw.newer_apps, User, Operator, lambda c: _rate_limit(gw, c)
    )
    add_map_routes(app, gw.maps, User, Operator)

    @app.websocket("/api/v1/events")
    async def events(ws: WebSocket) -> None:
        """The event stream (spec 13.2, decisions 0056, 0058). The first message must
        be {"token": ..., "run": ..., "since": ...} ("run" and "since" from the last
        event seen, when resuming); a browser cannot set an
        Authorization header on a WebSocket, and a token in the URL would end up
        in logs. Nothing a client sends afterwards is acted on."""
        await ws.accept()
        try:
            first = await asyncio.wait_for(ws.receive_json(), AUTH_TIMEOUT_S)
        except Exception:  # timeout, not JSON, or gone: no stream
            await _close(ws, CLOSE_UNAUTHORIZED, "the first message must carry a token")
            return
        given = first.get("token") if isinstance(first, dict) else None
        token = given if isinstance(given, str) else ""
        try:
            client = gw.clients.known(token)
        except StoreFailed as e:
            log.error("store failed on the event stream: %s", e)
            await _close(ws, CLOSE_TRY_AGAIN, STORE_UNAVAILABLE)
            return
        if client is None:
            await _close(ws, CLOSE_UNAUTHORIZED, "a valid token is required")
            return
        bus = gw.events
        sub = bus.subscribe(client, asyncio.get_running_loop())
        closed = asyncio.Event()

        async def reader() -> None:  # notices the client leaving; ignores what it says
            try:
                while (await ws.receive())["type"] != "websocket.disconnect":
                    pass
            finally:
                closed.set()

        listening = asyncio.create_task(reader())
        try:
            base = bus.seq  # every later event reaches this subscription's queue
            await ws.send_json({"type": "hello", "run": bus.run, "seq": base, "role": client.role})
            since, run = first.get("since"), first.get("run")
            if since is not None or run is not None:
                # A resume asked for. One it cannot honour, because what it names is
                # gone or malformed, is answered with resync, never silently treated
                # as a fresh start (decision 0081).
                valid = (
                    isinstance(since, int)
                    and not isinstance(since, bool)
                    and since >= 0
                    and (run is None or isinstance(run, str))
                )
                missed = bus.since(since, client, run) if valid else None
                if missed is None:
                    await ws.send_json({"type": "resync", "seq": base})
                else:
                    for event in missed:
                        if event.seq <= base:
                            await ws.send_json(event.json())
            coming: Event | None
            while not closed.is_set():
                try:
                    coming = await asyncio.wait_for(sub.queue.get(), 0.5)
                except TimeoutError:
                    coming = None
                # Asked of the store before every event: the command that revokes a token
                # is another process, which cannot tell this one (decision 0145).
                if gw.clients.known(token) is None:
                    await _close(ws, CLOSE_UNAUTHORIZED, "the token was revoked")
                    break
                if sub.too_slow:
                    await _close(ws, CLOSE_TOO_SLOW, "too slow: reconnect with since")
                    break
                if coming is not None and coming.seq > base:
                    await ws.send_json(coming.json())
        except StoreFailed as e:
            log.error("store failed on the event stream: %s", e)
            await _close(ws, CLOSE_TRY_AGAIN, STORE_UNAVAILABLE)
        except Exception:  # the client went away mid-send
            pass
        finally:
            bus.unsubscribe(sub)
            listening.cancel()

    return app


async def _close(ws: WebSocket, code: int, reason: str) -> None:
    with contextlib.suppress(Exception):  # already gone
        await ws.close(code, reason)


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
