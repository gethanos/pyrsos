# SPDX-License-Identifier: AGPL-3.0-or-later
"""The maps of this station, for its apps (decision 0179). They are files in a folder beside its
database. The operator gets one of a region while there is internet, or puts a file there himself;
from then on no map needs the internet."""

from __future__ import annotations

import http.client
import json
import logging
import re
import shutil
import ssl
import threading
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from secrets import token_hex
from typing import Any

from pyrsos.codec.tlv import valid_locator
from pyrsos.gateway.mapfile import Area, BadMap, MapFile, Plan, Read, cut, on_disk, plan

log = logging.getLogger("pyrsos.gateway")

# The maps of Protomaps, made of the data of OpenStreetMap: the list of those there are now, and
# where each is.
BUILDS = "https://build-metadata.protomaps.dev/builds.json"
BUILD = "https://build.protomaps.com/"
MADE_FOR = "4."  # the version of their contents that the apps were made for
TEXT = "© OpenStreetMap contributors, Protomaps"

ENDING = ".pmtiles"
ZOOM = 14  # the closest: a tile is then about 2 km wide, and has every road and path
TILES_MAX = 200_000
LEAST_KM, MOST_KM = 5, 200
WAIT_S = 30
TRIES = 3
SPARE = 200_000_000  # bytes of the disk that a map leaves free
LIST_MAX = 2_000_000


class MapsRefused(Exception):
    """``code`` is stable, for the page."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Ended(Exception):
    """The operator has ended the work."""


class Web:
    """Reads parts of files over HTTPS, one connection for all."""

    def __init__(self, ended: threading.Event | None = None) -> None:
        self._ended = ended or threading.Event()
        self._connection: http.client.HTTPConnection | None = None
        self._where = ""

    def get(self, url: str, offset: int | None = None, length: int = LIST_MAX) -> bytes:
        for tries_left in range(TRIES - 1, -1, -1):
            if self._ended.is_set():
                raise Ended
            try:
                return self._ask(url, offset, length)
            except (OSError, http.client.HTTPException) as e:
                self.close()
                if not tries_left:
                    raise OSError(f"{type(e).__name__}: {e}") from None
        raise AssertionError

    def _ask(self, url: str, offset: int | None, length: int) -> bytes:
        at = urllib.parse.urlsplit(url)
        if self._connection is None or self._where != at.netloc:
            self.close()
            self._connection = (
                http.client.HTTPConnection(at.netloc, timeout=WAIT_S)
                if at.scheme == "http"
                else http.client.HTTPSConnection(
                    at.netloc, timeout=WAIT_S, context=ssl.create_default_context()
                )
            )
            self._where = at.netloc
        headers = {"User-Agent": "pyrsos"}
        if offset is not None:
            headers["Range"] = f"bytes={offset}-{offset + length - 1}"
        self._connection.request("GET", at.path, headers=headers)
        answer = self._connection.getresponse()
        expected = 200 if offset is None else 206
        if answer.status != expected:
            raise OSError(f"{at.netloc} answered {answer.status}")
        found = answer.read(length + 1)
        if offset is not None and len(found) != length:
            raise OSError(f"{at.netloc} sent {len(found)} of {length} bytes")
        if answer.read(1):
            raise OSError(f"{at.netloc} sent too much")
        return found

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
        self._connection = None


def newest(builds: bytes) -> str:
    """The address of the newest map that the apps understand."""
    found = json.loads(builds)
    if not isinstance(found, list):
        raise ValueError("not a list of maps")
    keys = [
        str(b["key"])
        for b in found
        if isinstance(b, dict)
        and str(b.get("version", "")).startswith(MADE_FOR)
        and re.fullmatch(r"\d{8}\.pmtiles", str(b.get("key", "")))
    ]
    return BUILD + max(keys)


def middle_of(locator: str) -> tuple[float, float]:
    """The latitude and longitude in the middle of a Maidenhead locator."""
    text = locator.strip().upper()
    if not valid_locator(text):
        raise MapsRefused("locator")
    lon, lat, wide = 0.0, 0.0, 360.0
    for i in range(0, len(text), 2):
        steps, first = (18, "A") if i == 0 else (10, "0") if i % 4 == 2 else (24, "A")
        wide /= steps
        lon += (ord(text[i]) - ord(first)) * wide
        lat += (ord(text[i + 1]) - ord(first)) * wide / 2
    return lat + wide / 4 - 90, lon + wide / 2 - 180


def file_name(name: str) -> str:
    """Of a map that the operator called so."""
    plain = re.sub(r"[^\w -]", "", name).strip()[:60]
    if not plain:
        raise MapsRefused("map_name")
    return plain + ENDING


@dataclass(slots=True)
class Work:
    """Getting one map: first finding out what it has, then, once the operator agrees, its
    tiles."""

    name: str
    area: Area
    state: str = "looking"  # then "found", "getting"; or "failed"
    size: int = 0
    done: int = 0
    why: str = ""
    url: str = ""
    source: MapFile | None = None
    plan: Plan | None = None
    ended: threading.Event = field(default_factory=threading.Event)


class Maps:
    def __init__(self, folder: Path, web: Callable[[threading.Event], Web] = Web) -> None:
        self.folder, self._web = folder, web
        for left in folder.glob("*.part"):  # by a gateway that ended meanwhile
            left.unlink(missing_ok=True)
        self._open: dict[str, tuple[tuple[int, int], MapFile | None]] = {}
        self._one = threading.Lock()
        self.listeners: list[Callable[[], None]] = []  # hear that a map came, went or changed
        self._files()  # what is there from the start is no change
        self.work: Work | None = None

    def _files(self) -> dict[str, MapFile]:
        """Every map in the folder that can be read, by its name. It notices what has changed
        there, by whoever did it."""
        with self._one:
            before = self._usable()
            there = {}
            for path in sorted(self.folder.glob("*" + ENDING)):
                try:
                    about = path.stat()
                    there[path.name] = about.st_mtime_ns, about.st_size
                except OSError:
                    continue
            for name in self._open.keys() - there.keys():
                del self._open[name]
            for name, mark in there.items():
                if name in self._open and self._open[name][0] == mark:
                    continue
                try:
                    found = on_disk(self.folder / name)
                except (BadMap, OSError) as e:
                    log.warning("the map %s cannot be used: %s", name, e)
                    found = None
                self._open[name] = mark, found
            now = self._usable()
        if now != before:
            for listener in self.listeners:
                listener()
        return now

    def _usable(self) -> dict[str, MapFile]:
        return {name: map_ for name, (_, map_) in self._open.items() if map_ is not None}

    def view(self) -> dict[str, Any]:
        w = self.work  # before the files: a map that comes meanwhile is then among them
        files = self._files()
        return {
            "folder": str(self.folder),
            "maps": [
                {
                    "name": name.removesuffix(ENDING),
                    "bytes": self._open[name][0][1],
                    "west": m.header.west,
                    "south": m.header.south,
                    "east": m.header.east,
                    "north": m.header.north,
                }
                for name, m in files.items()
            ],
            "work": None
            if w is None
            else {"name": w.name, "state": w.state, "bytes": w.size, "done": w.done, "why": w.why},
        }

    def about(self) -> dict[str, Any] | None:
        """What an app is told: the closest zoom level, the area of each map (west, south, east
        and north), and whose data it is."""
        files = self._files()
        if not files:
            return None
        return {
            "zoom": max(m.header.zooms[1] for m in files.values()),
            "areas": [
                [m.header.west, m.header.south, m.header.east, m.header.north]
                for m in files.values()
            ],
            "text": TEXT,
        }

    def tile(self, z: int, x: int, y: int) -> bytes | None:
        for name, m in self._files().items():
            try:
                found = m.tile(z, x, y)
            except (BadMap, OSError) as e:
                log.warning("the map %s has a fault: %s", name, e)
                continue
            if found is not None:
                return found
        return None

    def remove(self, name: str) -> None:
        path = self.folder / file_name(name)
        if path.name not in self._files():
            raise MapsRefused("no_such_map")
        path.unlink(missing_ok=True)
        log.info("the map %s is removed", name)
        self._files()

    # ---- Getting one. ``look`` and ``get`` block for as long as they take, in a thread of
    # their own that does not keep the gateway from ending.

    def begin(self, locator: str, km: int) -> Work:
        if self.work is not None and self.work.state != "failed":
            raise MapsRefused("one_at_a_time")
        place = middle_of(locator)
        path = self.folder / file_name(f"{locator.strip().upper()} {km} km")
        if path.exists():
            raise MapsRefused("map_is_there")
        self.work = Work(path.name.removesuffix(ENDING), Area.around(*place, km))
        return self.work

    @staticmethod
    def in_the_background(what: Callable[[Work], None], work: Work) -> None:
        threading.Thread(target=what, args=(work,), name="map", daemon=True).start()

    def end(self) -> None:
        """What is under way ends, and nothing of it stays."""
        if self.work is not None:
            self.work.ended.set()
            self.work = None

    def _failed(self, work: Work, why: Exception) -> None:
        if isinstance(why, Ended):
            return
        log.warning("the map %s was not got: %s", work.name, why)
        work.state = "failed"
        work.why = str(why) if isinstance(why, MapsRefused) else "no_answer"
        if isinstance(why, BadMap):
            work.why = "nothing_there"

    def look(self, work: Work) -> None:
        web = self._web(work.ended)
        try:
            work.url = newest(web.get(BUILDS))
            work.source = MapFile(self._reader(web, work.url))
            work.plan = plan(work.source, work.area, ZOOM, TILES_MAX)
            work.size = work.plan.size
            work.state = "found"
        except (BadMap, OSError, ValueError, KeyError, Ended) as e:
            self._failed(work, e)
        finally:
            web.close()

    def agree(self) -> Work:
        work = self.work
        if work is None or work.state != "found":
            raise MapsRefused("no_such_map")
        self.folder.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(self.folder).free < work.size + SPARE:
            raise MapsRefused("disk_full")
        work.state = "getting"
        return work

    def get(self, work: Work) -> None:
        assert work.plan is not None and work.source is not None
        web = self._web(work.ended)
        # A file of its own: one that was ended may still run while the same map is got again.
        part = self.folder / f"{work.name} {token_hex(4)}.part"

        def told(done: int) -> None:
            if work.ended.is_set():
                raise Ended
            work.done = done

        try:
            read = self._reader(web, work.url)
            source = MapFile(read)  # it reads through this connection
            cut(source, read, work.plan, part, told)
            on_disk(part)
            if work.ended.is_set():
                raise Ended
            part.replace(self.folder / (work.name + ENDING))
            log.info("the map %s is there, %d bytes", work.name, work.size)
            if self.work is work:
                self.work = None
            self._files()
        except (BadMap, OSError, Ended) as e:
            self._failed(work, e)
        finally:
            web.close()
            part.unlink(missing_ok=True)

    @staticmethod
    def _reader(web: Web, url: str) -> Read:
        return lambda offset, length: web.get(url, offset, length)
