# SPDX-License-Identifier: AGPL-3.0-or-later
"""Files with the tiles of a map, in the format PMTiles 3 (decision 0179): reading one, and
cutting a region out of a larger one that is somewhere else, asking for no more than the region."""

from __future__ import annotations

import gzip
import struct
import threading
import zlib
from bisect import bisect_right
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from math import asinh, cos, floor, pi, radians, tan
from pathlib import Path
from typing import NamedTuple

HEADER = struct.Struct("<7sB11Q6B4iB2i")
MAGIC, VERSION = b"PMTiles", 3
PLAIN, GZIP, VECTOR = 1, 2, 1
ROOT_MAX = 16_257  # bytes: a reader gets the header and the root directory with one request
LEAF_ENTRIES = 4_096
DIRECTORY_MAX = 20_000_000  # bytes, unpacked
TILE_MAX = 8_000_000
ZOOM_MAX = 20
LEAVES_KEPT = 32
DEPTH_MAX = 4  # of directories
NORTH_MAX = 85.05  # degrees: where the projection ends
KM_A_DEGREE = 111.2

Read = Callable[[int, int], bytes]  # so many bytes from there on


class BadMap(ValueError):
    """The file is no map that can be used."""


class Entry(NamedTuple):
    """``run`` tiles from ``tile`` on are the same bytes; 0: a directory for those from there on."""

    tile: int
    run: int
    length: int
    offset: int


@dataclass(frozen=True, slots=True)
class Header:
    root: tuple[int, int]  # offset and length, as the three that follow
    metadata: tuple[int, int]
    leaves: tuple[int, int]
    data: tuple[int, int]
    packed: int  # how its directories are, and its tiles
    tiles_packed: int
    zooms: tuple[int, int]
    west: float
    south: float
    east: float
    north: float


def read_header(raw: bytes) -> Header:
    if len(raw) < HEADER.size or raw[:7] != MAGIC or raw[7] != VERSION:
        raise BadMap("not a map in the format PMTiles 3")
    v = HEADER.unpack(raw[: HEADER.size])
    packed, tiles_packed, kind, least, most = v[14:19]
    if kind != VECTOR or packed not in (PLAIN, GZIP) or tiles_packed not in (PLAIN, GZIP):
        raise BadMap("not a map of vector tiles that are plain or packed with gzip")
    if not 0 <= least <= most <= ZOOM_MAX:
        raise BadMap("its zoom levels make no sense")
    west, south, east, north = (n / 1e7 for n in v[19:23])
    return Header(
        (v[2], v[3]),
        (v[4], v[5]),
        (v[6], v[7]),
        (v[8], v[9]),
        packed,
        tiles_packed,
        (least, most),
        west,
        south,
        east,
        north,
    )


def unpacked(raw: bytes, how: int, most: int) -> bytes:
    if how == PLAIN:
        return raw
    try:
        unpack = zlib.decompressobj(wbits=31)
        out = unpack.decompress(raw, most)
    except zlib.error as e:
        raise BadMap(f"a part of the map is damaged: {e}") from None
    if not unpack.eof:
        raise BadMap("a part of the map is damaged or too large")
    return out


def read_directory(raw: bytes) -> list[Entry]:
    at = 0

    def number() -> int:
        nonlocal at
        value = shift = 0
        while True:
            if at >= len(raw) or shift > 63:
                raise BadMap("a directory of the map is damaged")
            value |= (raw[at] & 127) << shift
            at += 1
            if raw[at - 1] < 128:
                return value
            shift += 7

    count = number()
    if count > len(raw):  # each entry has at least 4 bytes
        raise BadMap("a directory of the map is damaged")
    tiles, tile = [], 0
    for _ in range(count):
        tile += number()
        tiles.append(tile)
    runs = [number() for _ in tiles]
    lengths = [number() for _ in tiles]
    entries: list[Entry] = []
    for tile, run, length in zip(tiles, runs, lengths, strict=True):
        offset = number()
        if offset == 0 and not entries:
            raise BadMap("a directory of the map is damaged")
        after = entries[-1].offset + entries[-1].length if entries else 0
        entries.append(Entry(tile, run, length, offset - 1 if offset else after))
    return entries


def write_directory(entries: Sequence[Entry]) -> bytes:
    out = bytearray()

    def number(value: int) -> None:
        while value > 127:
            out.append(value & 127 | 128)
            value >>= 7
        out.append(value)

    number(len(entries))
    before = 0
    for e in entries:
        number(e.tile - before)
        before = e.tile
    for e in entries:
        number(e.run)
    for e in entries:
        number(e.length)
    after = -1
    for e in entries:
        number(0 if e.offset == after else e.offset + 1)
        after = e.offset + e.length
    return gzip.compress(bytes(out), mtime=0)


def tile_number(z: int, x: int, y: int) -> int:
    """Its place on the curve that the format puts all tiles on."""
    number = ((1 << 2 * z) - 1) // 3
    for level in range(z - 1, -1, -1):
        side = 1 << level
        right, down = int(x & side > 0), int(y & side > 0)
        number += side * side * (3 * right ^ down)
        if not down:
            if right:
                x, y = side - 1 - x & side - 1, side - 1 - y & side - 1
            x, y = y, x
    return number


class MapFile:
    """A map that is read through ``read``, here or far away."""

    def __init__(self, read: Read) -> None:
        self._read = read
        self.header = h = read_header(read(0, HEADER.size))
        self._root = self._directory(*h.root)
        self._leaves: OrderedDict[int, list[Entry]] = OrderedDict()

    def _directory(self, offset: int, length: int) -> list[Entry]:
        if length > DIRECTORY_MAX:
            raise BadMap("a directory of the map is too large")
        return read_directory(
            unpacked(self._read(offset, length), self.header.packed, DIRECTORY_MAX)
        )

    def _leaf(self, e: Entry) -> list[Entry]:
        found = self._leaves.get(e.offset)
        if found is None:
            found = self._directory(self.header.leaves[0] + e.offset, e.length)
            if len(self._leaves) >= LEAVES_KEPT:
                self._leaves.popitem(last=False)
        self._leaves[e.offset] = found
        self._leaves.move_to_end(e.offset)
        return found

    def find(self, number: int) -> Entry | None:
        entries = self._root
        for _ in range(DEPTH_MAX):
            at = bisect_right(entries, number, key=lambda e: e.tile) - 1
            if at < 0:
                return None
            e = entries[at]
            if e.run:
                return e if number < e.tile + e.run else None
            entries = self._leaf(e)
        return None

    def tile(self, z: int, x: int, y: int) -> bytes | None:
        """Unpacked; None: the map has none there."""
        h = self.header
        if not h.zooms[0] <= z <= h.zooms[1] or not (0 <= x < 1 << z and 0 <= y < 1 << z):
            return None
        e = self.find(tile_number(z, x, y))
        if e is None or e.length > TILE_MAX:
            return None
        return unpacked(self._read(h.data[0] + e.offset, e.length), h.tiles_packed, TILE_MAX)

    def metadata(self) -> bytes:
        """As it is in the file."""
        return self._read(*self.header.metadata)


def on_disk(path: Path) -> MapFile:
    """It is opened for each part: no map is in use while the operator removes it."""
    one = threading.Lock()

    def read(offset: int, length: int) -> bytes:
        with one, path.open("rb") as file:
            file.seek(offset)
            found = file.read(length)
        if len(found) != length:
            raise BadMap("the file of the map is not whole")
        return found

    found = MapFile(read)
    start, length = found.header.data
    if path.stat().st_size < start + length:
        raise BadMap("the file of the map is not whole")
    return found


# ---- A region of a larger map.


@dataclass(frozen=True, slots=True)
class Area:
    """In degrees. Over the 180th meridian, ``west`` is below -180 or ``east`` above 180."""

    west: float
    south: float
    east: float
    north: float

    @classmethod
    def around(cls, lat: float, lon: float, km: float) -> Area:
        up = km / KM_A_DEGREE
        along = up / max(0.05, cos(radians(lat)))
        return cls(lon - along, max(-NORTH_MAX, lat - up), lon + along, min(NORTH_MAX, lat + up))

    def tiles(self, z: int) -> tuple[list[int], range]:
        side = 1 << z

        def down(lat: float) -> int:
            at = (1 - asinh(tan(radians(lat))) / pi) / 2
            return min(side - 1, max(0, int(at * side)))

        west, east = (floor((lon + 180) / 360 * side) for lon in (self.west, self.east))
        across = sorted({x % side for x in range(west, min(east, west + side - 1) + 1)})
        return across, range(down(self.north), down(self.south) + 1)


@dataclass(frozen=True, slots=True)
class Plan:
    """What a region consists of: its entries, whose offsets are in the larger map."""

    area: Area
    zoom: int
    entries: list[Entry]

    @property
    def size(self) -> int:
        """Bytes of tiles."""
        return sum(length for _, length in self.parts())

    def parts(self) -> list[tuple[int, int]]:
        """Each part of the larger map once, in its order."""
        return sorted({(e.offset, e.length) for e in self.entries})


def plan(source: MapFile, area: Area, zoom: int, most: int) -> Plan:
    """Raises BadMap if the region has more than ``most`` tiles."""
    zoom = min(zoom, source.header.zooms[1])
    wanted: list[int] = []
    for z in range(source.header.zooms[0], zoom + 1):
        across, down = area.tiles(z)
        if len(wanted) + len(across) * len(down) > most:
            raise BadMap("the region is too large")
        wanted += [tile_number(z, x, y) for x in across for y in down]
    entries: list[Entry] = []
    for number in sorted(wanted):  # so that each directory is asked for once
        e = source.find(number)
        if e is None:
            continue
        last = entries[-1] if entries else None
        if last and last.offset == e.offset and last.tile + last.run == number:
            entries[-1] = last._replace(run=last.run + 1)
        else:
            entries.append(Entry(number, 1, e.length, e.offset))
    if not entries:
        raise BadMap("the map has nothing there")
    return Plan(area, zoom, entries)


def together(
    parts: Iterable[tuple[int, int]], gap: int, most: int
) -> Iterator[list[tuple[int, int]]]:
    """Parts that are asked for at once: no more than ``gap`` bytes lie between two of them."""
    group: list[tuple[int, int]] = []
    for offset, length in parts:
        if group:
            first, (last, size) = group[0][0], group[-1]
            if offset - last - size > gap or offset + length - first > most:
                yield group
                group = []
        group.append((offset, length))
    if group:
        yield group


GAP, AT_ONCE = 65_536, 4_000_000  # bytes


def cut(source: MapFile, read: Read, wanted: Plan, path: Path, told: Callable[[int], None]) -> None:
    """Writes the region as a map of its own to ``path``. ``told`` gets the bytes of tiles that
    are there; what it raises ends the work."""
    h, parts = source.header, wanted.parts()
    places, at = {}, 0
    for offset, length in parts:
        places[offset, length] = at
        at += length
    entries = [e._replace(offset=places[e.offset, e.length]) for e in wanted.entries]
    root, leaves = write_directory(entries), b""
    size = LEAF_ENTRIES
    while len(root) > ROOT_MAX:
        pieces = [entries[i : i + size] for i in range(0, len(entries), size)]
        packed = [write_directory(piece) for piece in pieces]
        leaves = b"".join(packed)
        top: list[Entry] = []
        for piece, raw in zip(pieces, packed, strict=True):
            after = top[-1].offset + top[-1].length if top else 0
            top.append(Entry(piece[0].tile, 0, len(raw), after))
        root, size = write_directory(top), size * 2
    metadata = source.metadata()
    if h.packed == PLAIN:
        metadata = gzip.compress(metadata, mtime=0)
    starts = [HEADER.size]
    for section in (root, metadata, leaves):
        starts.append(starts[-1] + len(section))
    a = wanted.area
    west, south, east, north = (round(n * 1e7) for n in (a.west, a.south, a.east, a.north))
    half = 1_800_000_000
    middle = ((west + east) // 2 + half) % (2 * half) - half, (south + north) // 2
    if west < -half or east > half:  # over the 180th meridian: the format has no other way
        west, east = -half, half
    zooms = h.zooms[0], wanted.zoom
    sections = zip(starts, (len(root), len(metadata), len(leaves), at), strict=True)
    header = HEADER.pack(
        MAGIC,
        VERSION,
        *(n for section in sections for n in section),
        sum(e.run for e in entries),
        len(entries),
        len(parts),
        1,  # the tiles are in the order of their numbers
        GZIP,
        h.tiles_packed,
        VECTOR,
        *zooms,
        west,
        south,
        east,
        north,
        zooms[1],
        *middle,
    )
    with path.open("wb") as out:
        for section in (header, root, metadata, leaves):
            out.write(section)
        done = 0
        for group in together(parts, GAP, AT_ONCE):
            first, (last, length) = group[0][0], group[-1]
            raw = read(h.data[0] + first, last + length - first)
            for offset, length in group:
                out.write(raw[offset - first : offset - first + length])
                done += length
            told(done)
