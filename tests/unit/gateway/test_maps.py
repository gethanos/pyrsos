# SPDX-License-Identifier: AGPL-3.0-or-later
"""The maps of the station (decision 0179): reading one, and getting a region of a larger one
from a server that is a part of the test."""

from __future__ import annotations

import base64
import gzip
import json
import os
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from pyrsos.gateway import mapfile, maps
from pyrsos.gateway.api.app import create_app
from pyrsos.gateway.api.auth import Client
from pyrsos.gateway.events import EventBus
from pyrsos.gateway.mapfile import HEADER, Area, BadMap, Entry, MapFile, on_disk, tile_number
from pyrsos.gateway.maps import Maps, MapsRefused, Work
from tests.unit.gateway.test_apps import Api

CLOSEST = 7


def tiles_of(z: int, x: int, y: int) -> bytes:
    """What the tile has in it; the sea, in the north, is the same everywhere."""
    return b"sea" if y < (1 << z) // 4 else f"{z}/{x}/{y} ".encode() * 40


def world(
    closest: int = CLOSEST,
    leaf: int = 500,
    version: int = 3,
    content: Callable[[int, int, int], bytes] = tiles_of,
) -> bytes:
    """A map of the world with directories in leaves, as the large ones are."""
    numbers = sorted(
        (tile_number(z, x, y), content(z, x, y))
        for z in range(closest + 1)
        for x in range(1 << z)
        for y in range(1 << z)
    )
    data, places, entries = b"", {}, []
    for number, plain in numbers:
        raw = gzip.compress(plain, mtime=0)
        if raw not in places:
            places[raw] = len(data)
            data += raw
        last = entries[-1] if entries else None
        if last and last.offset == places[raw]:
            entries[-1] = last._replace(run=last.run + 1)
        else:
            entries.append(Entry(number, 1, len(raw), places[raw]))
    leaves, top = b"", []
    for i in range(0, len(entries), leaf):
        raw = mapfile.write_directory(entries[i : i + leaf])
        top.append(Entry(entries[i].tile, 0, len(raw), len(leaves)))
        leaves += raw
    root, about = mapfile.write_directory(top), gzip.compress(b'{"version":"4.1"}')
    sections = [root, about, leaves, data]
    starts = [HEADER.size + sum(map(len, sections[:i])) for i in range(4)]
    places_of = [n for at, one in zip(starts, sections, strict=True) for n in (at, len(one))]
    edge = (-1_800_000_000, -850_000_000, 1_800_000_000, 850_000_000)
    kinds = (1, 2, 2, 1, 0, closest)
    header = HEADER.pack(b"PMTiles", version, *places_of, 0, 0, 0, *kinds, *edge, 0, 0, 0)
    return header + b"".join(sections)


WORLD = world()


def read_world(offset: int, length: int) -> bytes:
    return WORLD[offset : offset + length]


def test_a_tile_has_the_number_that_the_format_gives_it() -> None:
    for at, number in (
        ((0, 0, 0), 0),
        ((1, 0, 0), 1),
        ((1, 0, 1), 2),
        ((1, 1, 1), 3),
        ((1, 1, 0), 4),
        ((2, 0, 0), 5),
        ((12, 3423, 1763), 19_078_479),
    ):
        assert tile_number(*at) == number


def test_every_tile_is_found() -> None:
    found = MapFile(read_world)
    for z in range(CLOSEST + 1):
        for x in range(1 << z):
            for y in range(1 << z):
                assert found.tile(z, x, y) == tiles_of(z, x, y)
    assert found.tile(CLOSEST + 1, 0, 0) is None
    assert found.tile(3, 8, 0) is None and found.tile(3, 0, -1) is None


def test_a_region_is_a_map_of_its_own(tmp_path: Path) -> None:
    source, asked = MapFile(read_world), []

    def read(offset: int, length: int) -> bytes:
        asked.append(length)
        return read_world(offset, length)

    area = Area.around(38, 23.7, 300)
    wanted = mapfile.plan(source, area, 6, 10_000)
    told: list[int] = []
    path = tmp_path / "region.pmtiles"
    mapfile.cut(source, read, wanted, path, told.append)
    assert told[-1] == wanted.size
    assert sum(asked) < len(WORLD) / 2
    region = on_disk(path)
    assert region.header.zooms == (0, 6)
    assert region.header.west == pytest.approx(area.west) and region.header.north < 41
    assert json.loads(gzip.decompress(region.metadata()))["version"] == "4.1"
    for z in range(7):
        across, down = area.tiles(z)
        for x in range(1 << z):
            for y in range(1 << z):
                there = x in across and y in down
                assert region.tile(z, x, y) == (tiles_of(z, x, y) if there else None)


@pytest.mark.parametrize(("lat", "lon"), [(-17.8, 178.4), (-16.8, -179.9)])
def test_a_region_over_the_180th_meridian_is_whole(tmp_path: Path, lat: float, lon: float) -> None:
    area, path = Area.around(lat, lon, 300), tmp_path / "region.pmtiles"
    wanted = mapfile.plan(MapFile(read_world), area, 6, 10_000)
    mapfile.cut(MapFile(read_world), read_world, wanted, path, lambda done: None)
    region = on_disk(path)
    assert (region.header.west, region.header.east) == (-180, 180)
    for x, there in ((0, True), (63, True), (1, False), (32, False)):
        assert (region.tile(6, x, 35) is not None) == there
    assert area.tiles(0)[0] == [0] and area.tiles(6)[0] == [0, 63]


def test_a_region_of_many_tiles_has_leaves(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mapfile, "ROOT_MAX", 200)
    monkeypatch.setattr(mapfile, "LEAF_ENTRIES", 50)
    source, path = MapFile(read_world), tmp_path / "region.pmtiles"
    wanted = mapfile.plan(source, Area(-180, -80, 179.9, 80), CLOSEST, 100_000)
    mapfile.cut(source, read_world, wanted, path, lambda done: None)
    region = on_disk(path)
    assert region.header.root[1] <= 200 < region.header.leaves[1]
    assert region.tile(7, 100, 90) == tiles_of(7, 100, 90)
    assert region.tile(7, 3, 20) == b"sea"


def test_a_region_may_be_too_large_or_empty() -> None:
    source = MapFile(read_world)
    with pytest.raises(BadMap, match="too large"):
        mapfile.plan(source, Area.around(0, 0, 5_000), CLOSEST, 1_000)


def test_what_is_no_map_is_refused(tmp_path: Path) -> None:
    png = HEADER.pack(b"PMTiles", 3, *[0] * 11, 1, 2, 2, 2, 0, 5, *[0] * 4, 0, 0, 0)
    for raw in (b"", b"<!doctype html>" * 20, world(0, version=2), png, WORLD[:200]):
        path = tmp_path / "x.pmtiles"
        path.write_bytes(raw)
        with pytest.raises(BadMap):
            on_disk(path)
    for raw in (b"", b"\xff" * 20, b"\x01\x00\x01\x05\x00", b"\x7f\x00"):
        with pytest.raises(BadMap):
            mapfile.read_directory(raw)
    bomb = gzip.compress(b"\0" * 1_000_000)
    with pytest.raises(BadMap):
        mapfile.unpacked(bomb, mapfile.GZIP, 1_000)
    with pytest.raises(BadMap):
        mapfile.unpacked(b"no gzip", mapfile.GZIP, 1_000)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    breaks = 0  # so many connections are closed without an answer
    ranges = True
    asked: list[str]


class Answer(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: Server

    def log_message(self, *about: object) -> None:
        pass

    def do_GET(self) -> None:
        self.server.asked.append(self.path)
        if self.server.breaks:
            self.server.breaks -= 1
            self.close_connection = True
            return
        if self.path == "/builds.json":
            builds = [
                {"key": "20260101.pmtiles", "version": "4.1.0"},
                {"key": "20270101.pmtiles", "version": "4.2.0"},
                {"key": "20280101.pmtiles", "version": "5.0.0"},
                {"key": "../20290101.pmtiles", "version": "4.3.0"},
                "x",
            ]
            return self.say(200, json.dumps(builds).encode())
        if self.path != "/20270101.pmtiles":
            return self.say(404, b"")
        if not self.server.ranges:
            return self.say(200, WORLD)
        first, last = map(int, self.headers["Range"].removeprefix("bytes=").split("-"))
        self.say(206, WORLD[first : last + 1])

    def say(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[Server]:
    found = Server(("127.0.0.1", 0), Answer)
    found.asked = []
    threading.Thread(target=found.serve_forever, daemon=True).start()
    here = f"http://127.0.0.1:{found.server_address[1]}/"
    monkeypatch.setattr(maps, "BUILDS", here + "builds.json")
    monkeypatch.setattr(maps, "BUILD", here)
    monkeypatch.setattr(maps, "SPARE", 0)
    yield found
    found.shutdown()
    found.server_close()


def test_a_map_is_got_once_the_operator_agrees(server: Server, tmp_path: Path) -> None:
    known = Maps(tmp_path / "maps")
    assert known.about() is None and known.tile(0, 0, 0) is None
    assert known.view()["maps"] == [] and known.view()["work"] is None
    server.breaks = 2
    work = known.begin("km18", 100)
    with pytest.raises(MapsRefused, match="one_at_a_time"):
        known.begin("KN10", 50)
    with pytest.raises(MapsRefused, match="no_such_map"):
        known.agree()
    known.look(work)
    assert work.state == "found" and 0 < work.size < len(WORLD)
    assert not (tmp_path / "maps").exists()  # nothing is got before
    assert known.agree() is work
    known.get(work)
    assert known.work is None
    (one,) = known.view()["maps"]
    assert one["name"] == "KM18 100 km"
    assert one["west"] < 23 < one["east"] and one["south"] < 38.5 < one["north"]
    about = known.about()
    assert about is not None and about["zoom"] == CLOSEST and "OpenStreetMap" in about["text"]
    assert known.tile(7, 72, 49) == tiles_of(7, 72, 49)
    assert known.tile(7, 0, 100) is None
    with pytest.raises(MapsRefused, match="map_is_there"):
        known.begin("KM18", 100)
    known.remove("KM18 100 km")
    assert known.view()["maps"] == [] and not list((tmp_path / "maps").iterdir())
    with pytest.raises(MapsRefused, match="no_such_map"):
        known.remove("../maps")


def test_no_internet_is_said_and_another_try_is_free(server: Server, tmp_path: Path) -> None:
    known = Maps(tmp_path)
    server.breaks = 3
    work = known.begin("KM18", 100)
    known.look(work)
    assert (work.state, work.why) == ("failed", "no_answer")
    server.ranges = False  # the whole map, which is no answer to what was asked
    work = known.begin("KM18", 100)
    known.look(work)
    assert (work.state, work.why) == ("failed", "no_answer")
    server.ranges = True
    work = known.begin("KM18", 100)
    known.look(work)
    assert work.state == "found"


def test_one_that_is_ended_leaves_nothing(server: Server, tmp_path: Path) -> None:
    known = Maps(tmp_path)
    work = known.begin("KM18", 200)
    known.look(work)
    known.agree()
    known.end()
    known.get(work)
    assert known.work is None and list(tmp_path.iterdir()) == []
    (tmp_path / "KM18 200 km.part").write_bytes(b"left")  # by a computer that was turned off
    assert Maps(tmp_path).view()["maps"] == [] and list(tmp_path.iterdir()) == []


def test_one_that_was_ended_does_not_touch_the_same_map_got_again(
    server: Server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    known = Maps(tmp_path)

    def agreed() -> Work:
        work = known.begin("KM18", 100)
        known.look(work)
        return known.agree()

    first = agreed()
    known.end()
    second, really = agreed(), mapfile.cut

    def while_the_first_still_runs(*about: Any) -> None:
        really(*about)
        monkeypatch.setattr(maps, "cut", really)
        known.get(first)

    monkeypatch.setattr(maps, "cut", while_the_first_still_runs)
    known.get(second)
    assert second.state == "getting" and known.work is None
    assert [p.name for p in tmp_path.iterdir()] == ["KM18 100 km.pmtiles"]
    # Ended after its last byte, it is not there either.
    known.remove("KM18 100 km")
    third = agreed()

    def then_ended(*about: Any) -> None:
        really(*about)
        known.end()

    monkeypatch.setattr(maps, "cut", then_ended)
    known.get(third)
    assert known.work is None and list(tmp_path.iterdir()) == []


def test_there_must_be_room(
    server: Server, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    known = Maps(tmp_path)
    work = known.begin("KM18", 50)
    known.look(work)
    monkeypatch.setattr(maps, "SPARE", 10**18)
    with pytest.raises(MapsRefused, match="disk_full"):
        known.agree()


def test_a_file_that_is_put_there_is_a_map(tmp_path: Path) -> None:
    known = Maps(tmp_path)
    (tmp_path / "broken.pmtiles").write_bytes(WORLD[:300])
    assert known.view()["maps"] == []
    (tmp_path / "mine.pmtiles").write_bytes(WORLD)
    assert [m["name"] for m in known.view()["maps"]] == ["mine"]
    assert known.tile(2, 1, 2) == tiles_of(2, 1, 2)


def test_a_map_that_comes_while_they_are_listed_is_not_lost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # It is under way or among the maps, never neither.
    known = Maps(tmp_path)
    known.work = Work("KM18 50 km", Area.around(38.0, 23.0, 50), state="getting")
    listed = known._files

    def files() -> dict[str, MapFile]:
        before = listed()
        (tmp_path / "KM18 50 km.pmtiles").write_bytes(WORLD)  # the other thread is done just now
        known.work = None
        return before

    monkeypatch.setattr(known, "_files", files)
    view = known.view()
    assert view["work"]["state"] == "getting" and view["maps"] == []
    view = known.view()
    assert view["work"] is None and [m["name"] for m in view["maps"]] == ["KM18 50 km"]


def test_every_change_of_the_maps_is_told_once(server: Server, tmp_path: Path) -> None:
    (tmp_path / "old.pmtiles").write_bytes(WORLD)
    known, told = Maps(tmp_path), []
    known.listeners.append(lambda: told.append(len(known.view()["maps"])))
    known.about()
    assert told == []  # what was there from the start
    (tmp_path / "mine.pmtiles").write_bytes(WORLD)
    known.about()
    known.tile(2, 1, 2)
    assert told == [2]
    os.utime(tmp_path / "mine.pmtiles", ns=(1, 1))  # another file with the same name
    known.about()
    assert told == [2, 2]
    known.remove("mine")
    assert told == [2, 2, 1]
    (tmp_path / "broken.pmtiles").write_bytes(WORLD[:300])
    known.about()
    assert told == [2, 2, 1]  # it is no map
    work = known.begin("KM18", 50)
    known.look(work)
    known.get(known.agree())
    assert told == [2, 2, 1, 2]  # with nobody looking


def test_the_page_hears_that_the_maps_changed(tmp_path: Path) -> None:
    known, bus = Maps(tmp_path), EventBus()
    bus.attach(None, None, maps=known)
    (tmp_path / "mine.pmtiles").write_bytes(WORLD)
    known.about()
    [event] = bus.kept
    assert (event.type, event.data) == ("maps.changed", {})
    for role, sees in (("viewer", False), ("user", True), ("operator", True)):
        assert event.visible_to(Client(1, "x", role)) is sees


def test_the_middle_of_a_locator() -> None:
    assert maps.middle_of("KN10") == pytest.approx((40.5, 23))
    assert maps.middle_of("km18vb") == pytest.approx((38.0625, 23.7917), abs=1e-3)
    for bad in ("", "KN1", "ZZ10", "KN10A"):
        with pytest.raises(MapsRefused, match="locator"):
            maps.middle_of(bad)


# ------------------------------------------------------------- the endpoints


@pytest.fixture
def api(tmp_path: Path) -> Iterator[Api]:
    found = Api(tmp_path)
    yield found
    found.a.store.close()
    found.b.store.close()


ENDPOINTS = [
    ("GET", "", "operator"),
    ("GET", "/about", "user"),
    ("POST", "", "operator"),
    ("POST", "/agree", "operator"),
    ("POST", "/end", "operator"),
    ("DELETE", "/x", "operator"),
    ("GET", "/0/0/0", "user"),
]


def maps_api(api: Api, folder: Path | None) -> Callable[..., Any]:
    api.gw.maps = None if folder is None else Maps(folder)
    http = TestClient(create_app(api.gw))

    def ask(method: str, path: str, role: str | None = "operator", **more: Any) -> Any:
        headers = {} if role is None else api.headers[role]
        return http.request(method, f"/api/v1/maps{path}", headers=headers, **more)

    return ask


def test_who_may_do_what(api: Api, tmp_path: Path) -> None:
    ask = maps_api(api, tmp_path / "maps")
    below = {"user": "viewer", "operator": "user"}
    for method, path, needed in ENDPOINTS:
        assert ask(method, path, None).status_code == 401
        assert ask(method, path, below[needed]).status_code == 403, (method, path)
        assert ask(method, path, needed).status_code not in (401, 403), (method, path)


def test_a_gateway_without_maps_says_so(api: Api) -> None:
    ask = maps_api(api, None)
    assert ask("GET", "/about").json() == {}
    assert ask("GET", "").json() == {"detail": "no_maps"}
    assert ask("GET", "/0/0/0").status_code == 503


def test_from_the_look_to_a_tile(api: Api, server: Server, tmp_path: Path) -> None:
    ask = maps_api(api, tmp_path / "maps")

    def until(state: str | None) -> Any:
        for _ in range(500):
            found = ask("GET", "").json()
            if (found["work"] or {}).get("state") == state:
                return found
            time.sleep(0.01)
        raise AssertionError(found)

    for body in ({"locator": "KM18", "km": 1}, {"locator": "KM18", "km": 1_000}, {"km": 50}):
        assert ask("POST", "", json=body).status_code == 422
    assert ask("POST", "", json={"locator": "ZZ18", "km": 50}).json() == {"detail": "locator"}
    assert ask("POST", "/agree").status_code == 404
    assert ask("POST", "", json={"locator": "KM18", "km": 50}).status_code == 202
    found = until("found")["work"]
    assert found["name"] == "KM18 50 km" and found["bytes"] > 0
    assert ask("POST", "", json={"locator": "KM18", "km": 50}).json() == {"detail": "one_at_a_time"}
    assert ask("POST", "/agree").status_code == 202
    assert [m["name"] for m in until(None)["maps"]] == ["KM18 50 km"]
    about, [there] = ask("GET", "/about", "user").json(), ask("GET", "").json()["maps"]
    assert about["zoom"] == CLOSEST
    assert about["areas"] == [[there[side] for side in ("west", "south", "east", "north")]]
    data = ask("GET", "/7/72/49", "user").json()["data"]
    assert base64.b64decode(data) == tiles_of(7, 72, 49)
    assert ask("GET", "/7/0/100", "user").json() == {"data": None}
    for path in ("/21/0/0", "/1/-1/0", "/1/a/0"):
        assert ask("GET", path, "user").status_code == 422
    assert ask("DELETE", "/KM18 50 km").status_code == 204
    assert ask("DELETE", "/KM18 50 km").json() == {"detail": "no_such_map"}
    assert ask("POST", "/end").status_code == 204
