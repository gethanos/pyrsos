# SPDX-License-Identifier: AGPL-3.0-or-later
r"""The coastlines and borders in the app with the map (decision 0171).

    python tools/apps/coastlines.py countries-10m.json \
        src/pyrsos/gateway/stationapps/station-map.html

reads the countries of Natural Earth at 1:10 million, which are in the public domain, as
TopoJSON (the npm package ``world-atlas`` has them), and writes them into the line of the app
that begins with ``const WORLD =``. A line keeps the points that move it by more than
``KEEP_DEG``, and islands smaller than ``SMALL_DEG`` are left out.

The text is a list of numbers in base 64, five bits to a character, the lowest first, the
sixth bit saying that more follow; the lowest bit of a number is its sign. For each line:
1 for a border or 0 for a coast, the number of points, the first point, and the steps to the
others, longitude before latitude, in units of ``UNIT_DEG``.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

KEEP_DEG, SMALL_DEG, UNIT_DEG = 0.02, 0.05, 0.02
DIGITS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
Point = tuple[float, float]


def lines(topology: dict[str, Any]) -> list[tuple[bool, list[Point]]]:
    """Each line of the map once, and whether two countries share it."""
    (sx, sy), (tx, ty) = (topology["transform"][k] for k in ("scale", "translate"))
    used: Counter[int] = Counter()

    def count(arcs: list[Any]) -> None:
        for arc in arcs:
            if isinstance(arc, list):
                count(arc)
            else:
                used[arc if arc >= 0 else ~arc] += 1

    for country in topology["objects"]["countries"]["geometries"]:
        count(country.get("arcs", []))
    out = []
    for number, steps in enumerate(topology["arcs"]):
        x = y = 0
        points = []
        for dx, dy in steps:
            x, y = x + dx, y + dy
            points.append((x * sx + tx, y * sy + ty))
        out.append((used[number] > 1, points))
    return out


def simpler(points: list[Point]) -> list[Point]:
    """Without the points that the line misses by no more than ``KEEP_DEG``."""
    (x1, y1), (x2, y2) = points[0], points[-1]
    length = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
    farthest, at = 0.0, 0
    for i, (x, y) in enumerate(points[1:-1], 1):
        if length:
            off = abs((y2 - y1) * x - (x2 - x1) * y + x2 * y1 - y2 * x1) / length
        else:
            off = ((x - x1) ** 2 + (y - y1) ** 2) ** 0.5
        if off > farthest:
            farthest, at = off, i
    if farthest <= KEEP_DEG:
        return [points[0], points[-1]]
    return simpler(points[: at + 1])[:-1] + simpler(points[at:])


def is_small(points: list[Point]) -> bool:
    spans = [max(values) - min(values) for values in zip(*points, strict=True)]
    return points[0] == points[-1] and max(spans) < SMALL_DEG


def digits(number: int) -> str:
    left = -number << 1 | 1 if number < 0 else number << 1
    out = ""
    while True:
        out += DIGITS[left & 31 | (32 if left > 31 else 0)]
        left >>= 5
        if not left:
            return out


def encode(topology: dict[str, Any]) -> str:
    out = []
    for border, points in lines(topology):
        if not border and is_small(points):
            continue
        units = [(round(x / UNIT_DEG), round(y / UNIT_DEG)) for x, y in simpler(points)]
        kept = [p for i, p in enumerate(units) if i == 0 or p != units[i - 1]]
        if len(kept) < 2:
            continue
        out += [int(border), len(kept)]
        before = (0, 0)
        for x, y in kept:
            out += [x - before[0], y - before[1]]
            before = x, y
    return "".join(map(digits, out))


def main(source: str, app: str) -> None:
    text = encode(json.loads(Path(source).read_text(encoding="utf-8")))
    path = Path(app)
    page = path.read_text(encoding="utf-8")
    page, found = re.subn(r'^const WORLD = ".*";$', f'const WORLD = "{text}";', page, flags=re.M)
    if found != 1:
        sys.exit(f"{app} has no line that begins with const WORLD =")
    path.write_text(page, encoding="utf-8", newline="\n")
    print(f"{len(text)} characters")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(*sys.argv[1:])
