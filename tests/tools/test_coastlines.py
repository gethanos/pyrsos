# SPDX-License-Identifier: AGPL-3.0-or-later
"""The map data of the station map (decision 0171)."""

import re
from pathlib import Path

from tools.apps.coastlines import DIGITS, UNIT_DEG, encode

APP = Path(__file__).parents[2] / "src/pyrsos/gateway/stationapps/station-map.html"


def numbers(text: str) -> list[int]:
    out, value, shift = [], 0, 0
    for c in text:
        digit = DIGITS.index(c)
        value |= (digit & 31) << shift
        shift += 5
        if digit < 32:
            out.append(-(value >> 1) if value & 1 else value >> 1)
            value = shift = 0
    return out


def lines(text: str) -> list[tuple[bool, list[tuple[float, float]]]]:
    left, out = iter(numbers(text)), []
    for border in left:
        x = y = 0
        points = []
        for _ in range(next(left)):
            x, y = x + next(left), y + next(left)
            points.append((x * UNIT_DEG, y * UNIT_DEG))
        out.append((border == 1, points))
    return out


def test_a_coast_and_a_border_are_written() -> None:
    topology = {
        "transform": {"scale": [1, 1], "translate": [-10, 20]},
        "arcs": [
            [[0, 0], [10, 0], [10, 0], [0, -30]],  # the point in the middle says nothing
            [[5, 5], [1, 1]],
        ],
        "objects": {
            "countries": {"geometries": [{"arcs": [[0, 1]]}, {"arcs": [[[~1]]]}, {"type": None}]}
        },
    }
    assert lines(encode(topology)) == [
        (False, [(-10, 20), (10, 20), (10, -10)]),
        (True, [(-5, 25), (-4, 26)]),
    ]


def test_the_app_has_the_world() -> None:
    [text] = re.findall(r'^const WORLD = "(.*)";$', APP.read_text(encoding="utf-8"), re.M)
    world = lines(text)
    everywhere = [point for _, points in world for point in points]
    assert min(x for x, _ in everywhere) < -179 and max(x for x, _ in everywhere) > 179
    assert max(y for _, y in everywhere) > 80 and len(everywhere) > 20_000
    assert {border for border, _ in world} == {True, False}
    assert any(abs(x - 23.1) < 0.6 and abs(y - 36.5) < 0.3 for x, y in everywhere)  # a cape
