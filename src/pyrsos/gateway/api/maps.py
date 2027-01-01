# SPDX-License-Identifier: AGPL-3.0-or-later
"""The endpoints for the maps of this station (decision 0179). Users read them; an operator gets
one and removes it. A gateway without a folder for maps answers 503 with ``no_maps``."""

import asyncio
import base64
import logging
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from pyrsos.gateway.logs import LOGGER
from pyrsos.gateway.mapfile import ZOOM_MAX
from pyrsos.gateway.maps import LEAST_KM, MOST_KM, Maps, MapsRefused

log = logging.getLogger(LOGGER)

Zoom = Annotated[int, Path(ge=0, le=ZOOM_MAX)]
Place = Annotated[int, Path(ge=0, lt=1 << ZOOM_MAX)]


class MapIn(BaseModel):
    """The region up to ``km`` from the middle of the locator, to each side."""

    model_config = ConfigDict(extra="forbid")
    locator: str = Field(min_length=4, max_length=10)
    km: int = Field(strict=True, ge=LEAST_KM, le=MOST_KM)


def add_map_routes(app: FastAPI, maps: Maps | None, User: Any, Operator: Any) -> None:
    def served() -> Maps:
        if maps is None:
            raise HTTPException(503, "no_maps")
        return maps

    @app.exception_handler(MapsRefused)
    async def refused(request: Request, exc: MapsRefused) -> Response:
        code = {"no_such_map": 404, "locator": 422, "map_name": 422}.get(exc.code, 409)
        return Response(f'{{"detail":"{exc.code}"}}', code, media_type="application/json")

    @app.get("/api/v1/maps")
    async def all_maps(c: Operator) -> dict[str, Any]:
        """The maps, and the one that is being got: ``looking``, ``found`` with its size in
        bytes, ``getting``, or ``failed`` with the reason."""
        return await asyncio.to_thread(served().view)

    @app.get("/api/v1/maps/about")
    async def about(c: User) -> dict[str, Any]:
        """The closest zoom level of the maps and whose data they are, or nothing."""
        found = None if maps is None else await asyncio.to_thread(maps.about)
        return found or {}

    @app.post("/api/v1/maps", status_code=202)
    async def look(body: MapIn, c: Operator) -> dict[str, Any]:
        """Asks on the internet what the map of a region would have. Nothing of it is got before
        the operator agrees."""
        known = served()
        work = known.begin(body.locator, body.km)
        log.info("%r looks for a map of %s", c.name, work.name)
        known.in_the_background(known.look, work)
        return await asyncio.to_thread(known.view)

    @app.post("/api/v1/maps/agree", status_code=202)
    async def agree(c: Operator) -> dict[str, Any]:
        known = served()
        work = known.agree()
        log.info("%r gets the map %s, %d bytes", c.name, work.name, work.size)
        known.in_the_background(known.get, work)
        return await asyncio.to_thread(known.view)

    @app.post("/api/v1/maps/end", status_code=204)
    async def end(c: Operator) -> None:
        """Said twice, it is no fault."""
        served().end()

    @app.delete("/api/v1/maps/{name}", status_code=204)
    async def remove(name: str, c: Operator) -> None:
        served().remove(name)

    @app.get("/api/v1/maps/{z}/{x}/{y}")
    async def tile(z: Zoom, x: Place, y: Place, c: User) -> dict[str, str | None]:
        """In base64, or null where no map has one."""
        found = await asyncio.to_thread(served().tile, z, x, y)
        return {"data": None if found is None else base64.b64encode(found).decode()}
