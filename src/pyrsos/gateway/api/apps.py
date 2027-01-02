# SPDX-License-Identifier: AGPL-3.0-or-later
"""The endpoints for apps (decision 0168). An operator adds, updates, turns on and off and
removes them; users read and finish an app's records, send new ones and keep its settings. A
gateway without apps answers 503 with the stable error ``no_apps``."""

import base64
import binascii
import logging
import secrets
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import FastAPI, Header, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from pyrsos.codec.callsign import is_canonical
from pyrsos.gateway.api.auth import Client
from pyrsos.gateway.appbox import boxed
from pyrsos.gateway.appfile import NotAnApp, read_app
from pyrsos.gateway.apps import ITEM_MAX, RECORD_MAX, SETTINGS_MAX, AppRefused, Apps
from pyrsos.gateway.logs import LOGGER
from pyrsos.gateway.newer_apps import NewerApps, digest_of, host_of
from pyrsos.gateway.registered import is_registered
from pyrsos.gateway.store import APP_BYTES, APP_RECORDS, SentRecord, StoredApp

APP_FILES = "/api/v1/apps"  # the one path whose request may hold a whole app
CURSOR_MAX = 2**63 - 1
Number = Annotated[int, Path(ge=1, le=CURSOR_MAX)]
TICKET_MS = 60_000  # how long an address that opens an app is good, once
TICKETS = 100
NEARLY = 0.8  # of what the store keeps for one app
PAGE = 100  # records in one answer; 20,000 bytes each at most

log = logging.getLogger(LOGGER)


class AppOnIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: bool = Field(strict=True)


class AppLooksIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    looks: bool = Field(strict=True)


class AppUpdateIn(BaseModel):
    """``digest`` names the file that the operator was shown."""

    model_config = ConfigDict(extra="forbid")
    digest: str = Field(min_length=64, max_length=64)


class AppRecordIn(BaseModel):
    """``data`` is in base64."""

    model_config = ConfigDict(extra="forbid")
    to: str = Field(min_length=1, max_length=12)
    data: str = Field(min_length=1, max_length=4 * (RECORD_MAX // 3 + 1))


class AppTransferIn(BaseModel):
    """``size`` bytes in records of ``piece``. ``away``: the operator says that the station is on
    no calling frequency. ``rest``: the radio rests for a minute after every 5."""

    model_config = ConfigDict(extra="forbid")
    to: str = Field(min_length=1, max_length=12)
    size: int = Field(strict=True)
    piece: int = Field(strict=True)
    away: bool = Field(default=False, strict=True)
    rest: bool = Field(default=True, strict=True)


class AppItemIn(BaseModel):
    """``data`` is in base64."""

    model_config = ConfigDict(extra="forbid")
    data: str = Field(max_length=4 * (ITEM_MAX // 3 + 1))


class AppSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    settings: str = Field(max_length=SETTINGS_MAX)


def _newer(a: StoredApp, newer: NewerApps | None) -> dict[str, Any]:
    """Where the gateway may look for newer files of ``a``, and what it found there. A gateway
    that looks for nothing, as in the demo, names no server."""
    if newer is None or a.ours or a.address is None:
        return {"server": None, "looks": False, "newer": None}
    file = newer.newer(a)
    return {
        "server": host_of(a.address),
        "looks": a.looks,
        "newer": None
        if file is None
        else {
            "release": file.release,
            "author": file.author,
            "licence": file.licence,
            "server": None if file.update is None else host_of(file.update),
            "digest": digest_of(file),
        },
    }


def _app(a: StoredApp, apps: Apps, newer: NewerApps | None) -> dict[str, Any]:
    goes_on = apps.goes_on_in_ms(a.id)
    transfer = apps.transfer(a.id)
    return {
        "id": a.id,
        "name": a.name,
        "release": a.release,
        "author": a.author,
        "licence": a.licence,
        "profile": f"0x{a.profile.profile_id:04X}",
        "version": a.profile.version,
        "identity": a.identity.hex(),
        "on": a.on,
        "ours": a.ours,
        "registered": is_registered(a.profile.profile_id, a.identity),
        "records": a.records,
        "records_bytes": a.records_bytes,
        "nearly_full": a.records >= NEARLY * APP_RECORDS or a.records_bytes >= NEARLY * APP_BYTES,
        "air_left_s": apps.airtime.left_ms(a.id) // 1_000,
        "transfer": None
        if transfer is None
        else {"to": transfer.peer, "left_s": max(0, transfer.left_ms) // 1_000},
        "goes_on_in_s": None if goes_on is None else -(-goes_on // 1_000),  # it waits for time
        **_newer(a, newer),
    }


def _bytes(data: str) -> bytes:
    try:
        return base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(422, "the data is not base64") from None


def _sent(s: SentRecord) -> dict[str, Any]:
    return {"id": s.id, "key": s.key, "to": s.peer, "state": s.state, "reason": s.reason}


def add_app_routes(
    app: FastAPI,
    apps: Callable[[], Apps | None],
    newer: Callable[[], NewerApps | None],
    User: Any,
    Operator: Any,
    rate_limit: Callable[[Client], None],
) -> None:
    def served() -> Apps:
        found = apps()
        if found is None:
            raise HTTPException(503, "no_apps")
        return found

    @app.exception_handler(AppRefused)
    async def refused(request: Request, exc: AppRefused) -> Response:
        status = {
            "no_such_app": 404,
            "no_such_record": 404,
            "record_size": 422,
            "item_name": 422,
            "too_large": 422,
            "too_many_waiting": 429,
        }
        code = status.get(exc.code, 409)
        body = f'{{"detail":"{exc.code}"}}'
        return Response(body, code, media_type="application/json")

    @app.get(APP_FILES)
    async def all_apps(c: User) -> list[dict[str, Any]]:
        return [_app(a, served(), newer()) for a in served().all()]

    @app.post(APP_FILES, status_code=201)
    async def add(
        request: Request, response: Response, c: Operator, update: bool = False
    ) -> dict[str, Any]:
        """The body is the app's file. A new app is off; another release of one that is here
        is taken with ``update`` only."""
        known = served()
        try:
            file = read_app(await request.body())
        except NotAnApp as e:
            raise HTTPException(422, str(e)) from None
        added = known.add(file, update)
        if update:
            response.status_code = 200
        log.info("app %r, %s, added by %r", added.name, added.release, c.name)
        return _app(added, known, newer())

    @app.patch("/api/v1/apps/{number}")
    async def turn(number: Number, body: AppOnIn, c: Operator) -> dict[str, Any]:
        known = served()
        turned = known.turn(number, body.on)
        log.info("app %r turned %s by %r", turned.name, "on" if body.on else "off", c.name)
        return _app(turned, known, newer())

    @app.delete("/api/v1/apps/{number}", status_code=204)
    async def remove(number: Number, c: Operator, with_records: bool = False) -> None:
        """409 ``records_waiting`` if the app has records it is not finished with, unless they
        may go too."""
        served().remove(number, with_records)
        log.info("app %d removed by %r", number, c.name)

    @app.post("/api/v1/apps/{number}/more")
    async def allow_more(number: Number, c: Operator) -> dict[str, Any]:
        """As much time on the air again, in the 60 minutes that follow."""
        known = served()
        allowed = known.allow_more(number)
        log.info("app %r allowed more time on the air by %r", allowed.name, c.name)
        return _app(allowed, known, newer())

    def looking() -> NewerApps:
        found = newer()
        if found is None:
            raise HTTPException(404, "this gateway looks for no newer apps")
        return found

    @app.put("/api/v1/apps/{number}/looks")
    async def let_it_look(number: Number, body: AppLooksIn, c: Operator) -> dict[str, Any]:
        """Whether the gateway may look for newer files at the address that the app names; it
        does so at once (decision 0181)."""
        known = served()
        allowed = await looking().allow(number, body.looks)
        log.info("newer files of the app %r: %s by %r", allowed.name, body.looks, c.name)
        return _app(allowed, known, newer())

    @app.post("/api/v1/apps/{number}/update")
    async def update_app(number: Number, body: AppUpdateIn, c: Operator) -> dict[str, Any]:
        known = served()
        updated = looking().update(number, body.digest)
        log.info("app %r, %s, updated by %r", updated.name, updated.release, c.name)
        return _app(updated, known, newer())

    tickets: dict[str, tuple[int, int]] = {}  # the app, and until when

    @app.post("/api/v1/apps/{number}/open")
    async def open_app(number: Number, c: User) -> dict[str, str]:
        """An address for the app's frame, good once: a browser sends no token with it."""
        known = served()
        known.get(number)
        now = known.runtime.clock.monotonic_ms()
        for old in [t for t, (_, until) in tickets.items() if until <= now]:
            del tickets[old]
        if len(tickets) >= TICKETS:
            raise HTTPException(429, "too many apps opened at once")
        ticket = secrets.token_urlsafe(24)
        tickets[ticket] = number, now + TICKET_MS
        return {"path": f"/apps/{ticket}"}

    @app.get("/apps/{ticket}", include_in_schema=False)
    async def app_page(ticket: str) -> Response:
        number, until = tickets.pop(ticket, (0, 0))
        known = served()
        good = known.runtime.clock.monotonic_ms() < until
        found = known.store.app_page(number) if good else None
        if found is None:
            raise HTTPException(404, "not found")
        page, policy = boxed(found)
        headers = {"Content-Security-Policy": policy}
        return Response(page, media_type="text/html; charset=utf-8", headers=headers)

    @app.get("/api/v1/apps/{number}/records")
    async def records(
        number: Number, c: User, after: Annotated[int, Query(ge=0, le=CURSOR_MAX)] = 0
    ) -> dict[str, Any]:
        """Those the app is not finished with, oldest first; ``more``: ask again after the
        last one."""
        known = served()
        known.get(number)
        found = known.store.app_records(number, after, PAGE + 1)
        return {
            "records": [
                {
                    "id": r.id,
                    "from": r.peer,
                    "arrived": r.arrived,
                    "data": base64.b64encode(r.data).decode(),
                }
                for r in found[:PAGE]
            ],
            "more": len(found) > PAGE,
        }

    @app.delete("/api/v1/apps/{number}/records", status_code=204)
    async def discard(number: Number, c: Operator) -> None:
        known = served()
        known.get(number)
        gone = known.store.app_finished(number, None)
        log.info("%d records of app %d discarded by %r", gone, number, c.name)

    @app.delete("/api/v1/apps/{number}/records/{record}", status_code=204)
    async def finished(number: Number, record: Number, c: User) -> None:
        """The app is finished with the record. Said twice, it is no fault."""
        known = served()
        known.get(number)
        known.store.app_finished(number, record)

    @app.post("/api/v1/apps/{number}/records", status_code=202)
    async def send(
        number: Number,
        body: AppRecordIn,
        c: User,
        response: Response,
        idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
    ) -> dict[str, Any]:
        """Sends a record to a station with which a session is open. What becomes of it
        follows as ``app.result`` in the events."""
        known = served()
        if not idempotency_key or len(idempotency_key) > 128:
            raise HTTPException(400, "an Idempotency-Key header of 1 to 128 characters is required")
        if not is_canonical(body.to):
            raise HTTPException(422, "not a valid callsign")
        data = _bytes(body.data)
        if known.store.app_sent_by_key(number, idempotency_key) is None:
            rate_limit(c)
        sent, new = known.send(number, idempotency_key, body.to, data)
        if not new:
            response.status_code = 200
        return _sent(sent)

    @app.get("/api/v1/apps/{number}/sent")
    async def sent(number: Number, c: User) -> list[dict[str, Any]]:
        """The last records the app sent and what became of them, newest first."""
        known = served()
        known.get(number)
        return [_sent(s) for s in known.store.app_sent(number, PAGE)]

    @app.delete("/api/v1/apps/{number}/sent")
    async def cancel(
        number: Number,
        c: User,
        idempotency_key: Annotated[str, Header(alias="Idempotency-Key", max_length=128)],
    ) -> dict[str, Any]:
        """The app withdraws the record that it sent with this key. What becomes of one that is
        under way follows in the events."""
        return _sent(served().cancel(number, idempotency_key))

    @app.get("/api/v1/apps/{number}/estimate")
    async def estimate(
        number: Number, c: User, to: str, size: int, piece: int = RECORD_MAX
    ) -> dict[str, Any]:
        """For how long ``size`` bytes, in records of ``piece``, would be on the air now, without
        repeats; whether they fit in the time that the app has left; and whether the station is on
        a calling frequency."""
        ms, fits, calling = served().estimate(number, to, size, piece)
        return {"seconds": -(-ms // 1_000), "fits": fits, "calling": calling}

    @app.post("/api/v1/apps/{number}/transfer")
    async def approve(number: Number, body: AppTransferIn, c: Operator) -> dict[str, Any]:
        """The operator approves a transfer (decision 0177). 409 ``calling_frequency``, or
        ``frequency_not_known`` if the gateway cannot tell and he has not said that it is none."""
        known = served()
        ms = known.approve(number, body.to, body.size, body.piece, body.away, body.rest)
        log.info(
            "app %r: %d bytes to %s, about %d s, approved by %r",
            known.get(number).name,
            body.size,
            body.to,
            -(-ms // 1_000),
            c.name,
        )
        return {"seconds": -(-ms // 1_000)}

    @app.delete("/api/v1/apps/{number}/transfer", status_code=204)
    async def end_transfer(number: Number, c: User) -> None:
        """What waits in it is not sent. Said twice, it is no fault."""
        served().end_transfer(number)

    @app.get("/api/v1/apps/{number}/items")
    async def items(number: Number, c: User) -> list[dict[str, Any]]:
        """The names under which the app keeps something."""
        known = served()
        known.get(number)
        return [{"name": name, "bytes": size} for name, size in known.store.app_items(number)]

    @app.get("/api/v1/apps/{number}/items/{name}")
    async def item(number: Number, name: str, c: User) -> dict[str, str]:
        found = served().item(number, name)
        if found is None:
            raise HTTPException(404, "no_such_item")
        return {"data": base64.b64encode(found).decode()}

    @app.put("/api/v1/apps/{number}/items/{name}", status_code=204)
    async def keep_item(number: Number, name: str, body: AppItemIn, c: User) -> None:
        served().keep_item(number, name, _bytes(body.data))

    @app.delete("/api/v1/apps/{number}/items/{name}", status_code=204)
    async def forget_item(number: Number, name: str, c: User) -> None:
        """Said twice, it is no fault."""
        known = served()
        known.get(number)
        known.store.forget_app_item(number, name)

    @app.get("/api/v1/apps/{number}/settings")
    async def settings(number: Number, c: User) -> dict[str, str]:
        known = served()
        known.get(number)
        return {"settings": known.store.app_settings(number)}

    @app.put("/api/v1/apps/{number}/settings", status_code=204)
    async def keep_settings(number: Number, body: AppSettingsIn, c: User) -> None:
        known = served()
        known.get(number)
        if len(body.settings.encode()) > SETTINGS_MAX:
            raise HTTPException(422, f"more than {SETTINGS_MAX} bytes")
        known.store.set_app_settings(number, body.settings)
