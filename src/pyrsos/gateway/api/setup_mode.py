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

Every setup endpoint but the claim needs the claimed operator token. They are
the terminal wizard's steps on the same shared module (``station_setup.py``):
the installed Hamlib and its models, the radio profiles, the radios found,
checking a full set of choices (the station file shown exactly as it will be
written, the notes, the checklist and the confirmations), the connection test
and the PTT test. The two tests open the radio's port only after the
confirmations are given, and one radio operation runs at a time: another
answers 409 ``radio_busy``. The port is opened for an operation and closed
after it; setup mode never holds it.

Saving (``POST /api/v1/setup/save``) creates the station file, never replacing
one, reads it back, and starts the gateway from it in the same process, on the
same port and store, so the token stays valid; the answer comes once that
start-up has finished, and setup mode then ends. A start-up that refuses ends
the gateway with status 1 and leaves the saved file.

The setup code (``SetupCode``) is 128 random bits made for each run, kept in
memory only and printed on standard output, never logged or stored. Claiming
it issues the first operator token; checking the code, counting a wrong one and
consuming a right one happen in one step under one lock. Five wrong codes
discard it until the gateway is started again; a claimed code cannot be claimed
again.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import ipaddress
import logging
import secrets
import tempfile
import threading
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Protocol

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
)
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from pyrsos.gateway.api.app import (
    CLOSE_TRY_AGAIN,
    SECURITY_HEADERS,
    STORE_UNAVAILABLE,
    UI_FILES,
    BodyLimit,
    _profile,
    _ui_file,
)
from pyrsos.gateway.api.auth import Client, new_token, token_hash
from pyrsos.gateway.config import ConfigError, GatewayConfig, load_config
from pyrsos.gateway.logs import LOGGER
from pyrsos.gateway.ptt_test import ptt_test
from pyrsos.gateway.radio.discovery import Discovery, discover
from pyrsos.gateway.radio.hamlib import Hamlib, HamlibError
from pyrsos.gateway.radio.profiles import PTT_METHODS, SERIAL_SPEEDS, RadioProfile, load_profiles
from pyrsos.gateway.radio.rigctld import ConnectionReport, RadioSettings
from pyrsos.gateway.startup import StartupError
from pyrsos.gateway.station_setup import (
    DUMMY_LOAD_CONFIRMATION,
    STORE_NAME,
    TUNER_NOTE,
    Choices,
    Confirmation,
    InvalidChoice,
    SetupError,
    candidate_rates,
    confirmations,
    connection_hint,
    connection_test,
    create_station_file,
    modem_missing,
    paired_card,
    profile_state,
    profiles_for_model,
    radio_label,
    radio_settings,
    report_lines,
    resolve,
    safe_to_open,
    station_toml,
    suggested_profiles,
    tuner_offered,
)
from pyrsos.gateway.store import Store, StoreFailed

SETUP_MODE = "setup_mode"
LOCAL_ONLY = "setup_local_only"
CODE_WRONG = "setup_code_wrong"
CODE_GONE = "setup_code_unavailable"  # claimed, or discarded after too many wrong codes
NAME_TAKEN = "client_name_taken"
NOT_JSON = "json_required"
RADIO_BUSY = "radio_busy"
CONFIRMATIONS_NEEDED = "confirmations_required"
SETUP_FINISHED = "setup_finished"
MODELS_SHOWN = 50
PTT_TEST_MAX_S = 10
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


class ChoicesIn(BaseModel):
    """Every choice of setup at once, as the browser sends them (decision 0094,
    point 5); ``confirmations`` are the statements made before the port opens."""

    model_config = ConfigDict(extra="forbid")
    device: str = Field(min_length=1, max_length=512)
    callsign: str = Field(min_length=1, max_length=12)
    ptt: str = Field(min_length=1, max_length=8)
    usb_path: str | None = Field(default=None, max_length=256)
    profile: str | None = Field(default=None, max_length=64)
    hamlib_model: int | None = Field(default=None, ge=1, strict=True)
    serial_speed: int | None = Field(default=None, ge=1, strict=True)
    audio: str | None = Field(default=None, max_length=256)
    tuner: bool = Field(default=False, strict=True)
    confirmations: dict[str, bool] = Field(default_factory=dict, max_length=8)


class PttTestIn(ChoicesIn):
    """The PTT test's own statements: how long, and the frequency the operator
    confirmed the radio may transmit on; the test refuses any other."""

    seconds: int = Field(default=2, ge=1, le=PTT_TEST_MAX_S, strict=True)
    frequency_hz: int = Field(gt=0, strict=True)


class Tester(Protocol):
    """The connection test, ``station_setup.connection_test`` or a stand-in."""

    async def __call__(
        self, settings: RadioSettings, *, rates: Sequence[int] = ()
    ) -> ConnectionReport: ...


PttTester = Callable[..., Coroutine[Any, Any, bool]]


@dataclass
class SetupMode:
    """What the gateway serves in setup mode."""

    store: Store
    port: int
    code: SetupCode = field(default_factory=SetupCode)
    hamlib: Hamlib = field(default_factory=Hamlib)
    profiles: Mapping[str, RadioProfile] = field(default_factory=load_profiles)
    find_devices: Callable[[], Discovery] | None = None
    modem_missing: Callable[[], str | None] = modem_missing
    tester: Tester = connection_test
    ptt_tester: PttTester = ptt_test
    radio: asyncio.Lock = field(default_factory=asyncio.Lock)  # one radio operation at a time
    # Saving: where the station file goes, and the gateway's start-up from it,
    # which returns the running gateway or raises StartupError.
    station_file: Path | None = None
    start: Callable[[Path], Awaitable[Any]] | None = None
    finished: asyncio.Event = field(default_factory=asyncio.Event)  # setup mode may end
    saved: bool = False
    running: Any = None  # the gateway started from the saved file
    refused: str | None = None  # why start-up refused it

    @contextlib.asynccontextmanager
    async def radio_operation(self) -> AsyncIterator[None]:
        """The one radio operation that may run: 409 radio_busy while another
        does. Nothing awaits between the check and taking the lock, so two
        requests cannot both pass the check."""
        if self.radio.locked():
            raise HTTPException(409, RADIO_BUSY)
        async with self.radio:
            yield

    def found(self) -> Discovery:
        return (self.find_devices or (lambda: discover(self.profiles)))()

    def choices(self, body: ChoicesIn) -> tuple[Choices, list[str]]:
        return resolve(
            self.hamlib,
            self.profiles,
            self.found(),
            device=body.device,
            callsign=body.callsign,
            ptt=body.ptt,
            usb_path=body.usb_path,
            profile=body.profile,
            hamlib_model=body.hamlib_model,
            serial_speed=body.serial_speed,
            audio=body.audio,
            tuner=body.tuner,
            missing=self.modem_missing,
        )


class Collected:
    """The PTT test's lines, for the answer; it is never asked anything, since
    the browser gives its statements before the test starts."""

    def __init__(self) -> None:
        self.lines: list[str] = []

    def say(self, text: str = "") -> None:
        self.lines.append(text.strip())

    def ask(self, question: str, default: str | None = None) -> str:
        raise SetupError(f"not answered before the test: {question}")


def _shown(x: Confirmation) -> dict[str, str]:
    return {"key": x.key, "statement": x.statement, "why": x.why}


def view(c: Choices, notes: list[str], port: int) -> dict[str, Any]:
    """A full set of choices, as setup shows it before anything opens; the file
    as the save writes it, with the port setup runs on."""
    return {
        "file": station_toml(c, STORE_NAME, port),
        "notes": notes,
        "checklist": list(c.checklist),
        "confirmations": [_shown(x) for x in confirmations(c)],
        "tuner_offered": tuner_offered(c),
        "tuner_note": TUNER_NOTE if tuner_offered(c) else None,
        "modem": c.modem,
        "ptt_testable": c.ptt in ("cat", "rts", "dtr"),
        "ptt_confirmation": _shown(DUMMY_LOAD_CONFIRMATION),
    }


def _needs_confirmations(c: Choices, given: Mapping[str, bool]) -> None:
    if not safe_to_open(c, given):
        needed = [x.key for x in confirmations(c) if given.get(x.key) is not True]
        raise HTTPException(422, {"error": CONFIRMATIONS_NEEDED, "needed": needed})


def _config(c: Choices, profiles: Mapping[str, RadioProfile]) -> GatewayConfig:
    """The station file these choices write, read as the gateway reads it,
    without writing the station file itself."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "station.toml"
        path.write_text(station_toml(c, STORE_NAME), encoding="utf-8")
        try:
            return load_config(path, profiles)
        except ConfigError as e:  # a setup bug: say so plainly
            raise SetupError(f"the station file does not read back: {e}") from e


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

    @app.exception_handler(InvalidChoice)
    async def invalid_choice(request: Request, exc: InvalidChoice) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(SetupError)
    async def setup_error(request: Request, exc: SetupError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc)})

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
        elif path.startswith("/api/v1/setup/") and setup.saved:
            response = JSONResponse(status_code=409, content={"detail": SETUP_FINISHED})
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

    async def operator(authorization: Annotated[str | None, Header()] = None) -> Client:
        """The claimed token, or any operator token in the store."""
        scheme, _, token = (authorization or "").partition(" ")
        found = (
            setup.store.client_by_token(token_hash(token))
            if scheme.lower() == "bearer" and token
            else None
        )
        if found is None:
            raise HTTPException(
                401, "a valid bearer token is required", {"WWW-Authenticate": "Bearer"}
            )
        client = Client(*found)
        if not client.may("operator"):
            raise HTTPException(403, "needs the operator role")
        return client

    allowed = Depends(operator)  # a default, as the annotations here are strings

    async def body(request: Request, model: type[BaseModel]) -> Any:
        _json_body(request)
        try:
            return model.model_validate_json(await request.body())
        except ValidationError as e:
            detail = [{k: x[k] for k in ("type", "loc", "msg") if k in x} for x in e.errors()]
            raise HTTPException(422, detail) from None

    @app.get("/api/v1/setup/hamlib")
    async def hamlib(_: Client = allowed) -> dict[str, Any]:
        try:
            version, models = setup.hamlib.version(), setup.hamlib.models()
        except HamlibError as e:
            raise SetupError(str(e)) from None
        return {"version": version, "models": len(models.models), "unread": len(models.unread)}

    @app.get("/api/v1/setup/models")
    async def models(
        q: Annotated[str, Query(min_length=1, max_length=64)], _: Client = allowed
    ) -> dict[str, Any]:
        """Models of the installed Hamlib that match every word of ``q``, at most
        MODELS_SHOWN, each with the Pyrsos profiles for it."""
        try:
            found = setup.hamlib.models().search(q)
        except HamlibError as e:
            raise SetupError(str(e)) from None
        return {
            "matches": len(found),
            "models": [
                {
                    "number": m.number,
                    "label": m.label,
                    "status": m.status,
                    "profiles": [p.id for p in profiles_for_model(m.number, setup.profiles)],
                }
                for m in found[:MODELS_SHOWN]
            ],
        }

    @app.get("/api/v1/setup/options")
    async def options(_: Client = allowed) -> dict[str, Any]:
        """The PTT methods and CAT rates setup takes, so a front end offers no
        other."""
        return {"ptt_methods": list(PTT_METHODS), "serial_speeds": list(SERIAL_SPEEDS)}

    @app.get("/api/v1/setup/profiles")
    async def profiles(_: Client = allowed) -> list[dict[str, Any]]:
        return [{**_profile(p), "state": profile_state(p)} for p in setup.profiles.values()]

    @app.get("/api/v1/setup/radios")
    async def radios(_: Client = allowed) -> dict[str, Any]:
        """The radios found on USB, each with its serial ports, the sound card
        paired with it and the profiles its USB identity suggests; ``identified``
        when that identity names the radio itself, not a bridge chip that
        interfaces use too (decision 0085)."""
        found = setup.found()
        shown = []
        for r in found.radios:
            card, note = paired_card(r)
            suggested = suggested_profiles(r, setup.profiles)
            shown.append(
                {
                    "usb_path": r.usb.path,
                    "label": radio_label(r, setup.profiles),
                    "product": r.usb.product_name or f"USB {r.usb.vendor}:{r.usb.product}",
                    "identified": bool(
                        suggested and suggested[0].usb is not None and suggested[0].usb.names_radio
                    ),
                    "ports": [
                        {
                            "id": p.id,
                            "device": p.device,
                            "name": p.name,
                            "interface": p.interface,
                            "stable": p.stable,
                        }
                        for p in r.serial
                    ],
                    "audio": None if card is None else card.id,
                    "audio_note": note,
                    "profiles": [p.id for p in suggested],
                }
            )
        cards = [{"id": c.id, "name": c.name, "product": c.usb.product_name} for c in found.audio]
        return {"radios": shown, "cards": cards}

    @app.post("/api/v1/setup/check")
    async def check(request: Request, _: Client = allowed) -> dict[str, Any]:
        """A full set of choices checked, and the station file they write shown
        exactly as it will be written; nothing is opened."""
        given = await body(request, ChoicesIn)
        c, notes = setup.choices(given)
        safe_to_open(c, given.confirmations)  # the statements given go into the file shown
        return view(c, notes, setup.port)

    @app.post("/api/v1/setup/connection-test")
    async def connection(request: Request, _: Client = allowed) -> dict[str, Any]:
        """The connection test (read commands only, decision 0085), after the
        confirmations the terminal wizard asks before it opens the port. Without
        a CAT rate given, the gateway finds it, the port opened once, and
        answers it as ``serial_speed`` (decision 0094); a failed test answers
        what to check."""
        given = await body(request, ChoicesIn)
        c, _notes = setup.choices(given)
        _needs_confirmations(c, given.confirmations)
        rates = candidate_rates(c) if given.serial_speed is None else []
        async with setup.radio_operation():
            report = await setup.tester(radio_settings(c), rates=rates)
        log.info("setup: connection test %s", "passed" if report.ok else "failed")
        return {
            "ok": report.ok,
            "frequency_hz": report.frequency_hz,
            "mode": report.mode,
            "serial_speed": report.serial_speed if rates else c.serial_speed,
            "lines": report_lines(report) if report.ok else list(report.problems),
            "hint": None if report.ok else connection_hint(c, rate_found=bool(rates)),
        }

    @app.post("/api/v1/setup/ptt-test")
    async def ptt(request: Request, _: Client = allowed) -> dict[str, Any]:
        """The PTT test (decision 0089) through the transmit controller, as
        ``ptt_test.py`` runs it: its own statement that a dummy load is connected,
        besides those before the port opens, and the radio keyed only on the
        frequency the operator confirmed, for at most ten seconds."""
        given = await body(request, PttTestIn)
        c, _notes = setup.choices(given)
        _needs_confirmations(c, given.confirmations)
        key = DUMMY_LOAD_CONFIRMATION.key
        if given.confirmations.get(key) is not True:
            raise HTTPException(422, {"error": CONFIRMATIONS_NEEDED, "needed": [key]})
        if c.ptt not in ("cat", "rts", "dtr"):
            raise InvalidChoice(f"PTT by {c.ptt} cannot be keyed or read back by the gateway")
        config = _config(c, setup.profiles)
        collected = Collected()
        async with setup.radio_operation():
            log.info("setup: PTT test on %d Hz for %d s", given.frequency_hz, given.seconds)
            released = await setup.ptt_tester(
                config,
                collected,
                given.seconds,
                True,  # stated: the dummy-load confirmation, checked above
                setup.hamlib,
                setup.find_devices,
                confirm=lambda hz, seconds: hz == given.frequency_hz,
            )
        log.info("setup: PTT test %s", "released" if released else "not verified released")
        return {"released": released, "lines": collected.lines}

    @app.post("/api/v1/setup/save")
    async def save(request: Request, background: BackgroundTasks, _: Client = allowed) -> Any:
        """Creates the station file from every choice (decision 0094, point 6),
        never replacing one, and starts the gateway from it; answers once that
        start-up has finished. Start-up opens the radio's port, so the save needs
        the statements the connection test does. Runs as a radio operation, so one
        save at a time."""
        given = await body(request, ChoicesIn)
        c, _notes = setup.choices(given)
        _needs_confirmations(c, given.confirmations)
        path, start = setup.station_file, setup.start
        if path is None or start is None:
            raise SetupError("this gateway was not started to save a station file")
        async with setup.radio_operation():
            create_station_file(path, station_toml(c, STORE_NAME, setup.port), setup.profiles)
            setup.saved = True  # the setup endpoints close
            log.info("setup: wrote %s; the gateway starts from it", path)
            background.add_task(setup.finished.set)  # once the answer is sent
            try:
                setup.running = await start(path)
            except StartupError as e:
                setup.refused = str(e)
                log.error("setup: start-up refused %s: %s", path, e)
                return JSONResponse(
                    status_code=409,
                    content={"detail": str(e), "station_file": str(path), "started": False},
                )
        return {
            "station_file": str(path),
            "started": True,
            "inhibited": setup.running.started.inhibited,
        }

    @app.websocket("/api/v1/events")
    async def events(ws: WebSocket) -> None:
        await ws.close(code=CLOSE_TRY_AGAIN, reason=SETUP_MODE)

    return app


def announce(setup: SetupMode, hostname: str, station_file: str) -> str:
    """What setup mode prints on standard output: the address, the code, the way
    in from another machine, and the terminal wizard, which sets up a station as
    well (decision 0094, point 8). Printed, never logged."""
    p = setup.port
    return (
        "Setup mode: no station file yet.\n"
        f"  Open http://127.0.0.1:{p}/ in a browser on this machine and type the setup code.\n"
        f"  Setup code: {setup.code.shown()}\n"
        "  From another machine, open an SSH tunnel and use the same address there:\n"
        f"    ssh -L {p}:127.0.0.1:{p} {hostname}\n"
        "  The code works once, in this run only.\n"
        "  Or set up in a terminal instead, with the gateway stopped:\n"
        f"    uv run python -m pyrsos.gateway.setup {station_file}\n"
    )
