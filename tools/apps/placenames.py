# SPDX-License-Identifier: AGPL-3.0-or-later
"""The names of countries and cities in the app with the map (decision 0171).

    python tools/apps/placenames.py ne_50m_admin_0_countries.geojson \\
        ne_50m_populated_places.geojson cities1000.txt \\
        src/pyrsos/gateway/stationapps/station-map.html

reads two files of Natural Earth 5.1.2, which is in the public domain (``geojson/`` of the
repository ``natural-earth-vector``), and one of GeoNames (CC BY 4.0, geonames.org), and writes
them into the lines of the app that begin with ``const COUNTRIES =``, ``const CITIES =`` and
``const TOWNS =``. A country is named if it has a code in ISO 3166.

A country or city is ``rank,longitude,latitude,English,Greek,Spanish``, in hundredths of a degree
and without the Spanish if it is the English, and
a town ``longitude,latitude,name,Greek``, without the Greek if there is none.
Between two places is a ``;``, and the most important is first.

The towns are there to find one's own place by. One with fewer than ``TOWN_PEOPLE`` is left out,
and so is one that has a larger one nearer than ``APART_KM``, or ``APART_LARGE_KM`` if it has
``LARGE_PEOPLE`` itself: so there are some everywhere, and not only where many people live.
"""

from __future__ import annotations

import json
import re
import sys
import unicodedata
from difflib import SequenceMatcher
from math import cos, hypot, radians
from pathlib import Path
from typing import Any

TOWN_PEOPLE, APART_KM = 2_000, 25
LARGE_PEOPLE, APART_LARGE_KM = 20_000, 10
DEGREE_KM = 111.2
# A part of a town, one that is no more, and the like: not places to find oneself by.
NO_TOWNS = {"PPLCH", "PPLH", "PPLQ", "PPLW", "PPLX"}
LATIN = dict(zip("αβγδεζηθικλμνξοπρσςτυφχψω", "avgdezitiklmnxoprsstyfhpo", strict=True))

# Natural Earth has the formal names of these in Greek, and a map needs the short ones.
SHORT = {
    "China": "Κίνα",
    "Dem. Rep. Congo": "Λ.Δ. Κονγκό",
    "Guatemala City": "Γουατεμάλα",
    "Ireland": "Ιρλανδία",
    "Taiwan": "Ταϊβάν",
    "United States of America": "ΗΠΑ",
}
# And in Spanish.
SHORT_SPANISH = {
    "China": "China",
    "Congo": "Congo",
    "Dem. Rep. Congo": "R. D. del Congo",
    "Micronesia": "Micronesia",
    "Minneapolis": "Minneapolis",
    "St. Louis": "St. Louis",
    "Taiwan": "Taiwán",
    "United States of America": "EE. UU.",
    "eSwatini": "Esuatini",
}


def short(name: str) -> str:
    """Without what follows a comma or stands in brackets, as in ``Washington, D.C.``"""
    return " ".join(re.sub(r"[,;(].*", "", name).split())


def place(rank: int, lon: float, lat: float, english: str, greek: str, spanish: str) -> str:
    english = short(english)
    greek = SHORT.get(english, short(greek))
    spanish = SHORT_SPANISH.get(english, short(spanish))
    named = f"{rank},{round(lon * 100)},{round(lat * 100)},{english},{greek}"
    return named if spanish == english else f"{named},{spanish}"


def countries(collection: dict[str, Any]) -> str:
    named = [f["properties"] for f in collection["features"]]
    named = [p for p in named if re.fullmatch("[A-Z]{2}", p["ISO_A2_EH"])]
    named.sort(key=lambda p: (p["LABELRANK"], p["NAME"]))
    return ";".join(
        place(p["LABELRANK"], p["LABEL_X"], p["LABEL_Y"], p["NAME"], p["NAME_EL"], p["NAME_ES"])
        for p in named
    )


def cities(collection: dict[str, Any]) -> str:
    named = [f["properties"] for f in collection["features"]]
    named.sort(key=lambda p: (p["SCALERANK"], -p["POP_MAX"], p["NAME"]))
    return ";".join(
        place(p["SCALERANK"], p["LONGITUDE"], p["LATITUDE"], p["NAME"], p["NAME_EL"], p["NAME_ES"])
        for p in named
    )


def plain(name: str) -> str:
    """In small letters without accents, and Greek in Latin ones."""
    apart = unicodedata.normalize("NFD", name.lower())
    return "".join(LATIN.get(c, c) for c in apart if not unicodedata.combining(c))


def greek_name(name: str, others: str) -> str:
    """Of the names in Greek, today's one that is most like ``name``. GeoNames does not say
    which of them is in use."""
    greek = [o for o in others.split(",") if re.fullmatch("[\u0386-\u03ce .'-]+", o)]
    accented = [o for o in greek if re.search("[άέήίόύώΐΰΆΈΉΊΌΎΏ]", o) and not o.isupper()]
    return max(
        accented or greek,
        key=lambda o: SequenceMatcher(None, plain(o), plain(name)).ratio(),
        default="",
    )


def towns(rows: str, cities: dict[str, Any]) -> str:
    """The towns that are not ``cities`` already, the largest first."""
    kept: dict[tuple[int, int], list[tuple[float, float]]] = {}

    def keep(lon: float, lat: float) -> None:
        kept.setdefault((int(lon // 1), int(lat // 1)), []).append((lon, lat))

    def alone(lon: float, lat: float, km: float) -> bool:
        narrow = max(0.1, cos(radians(lat)))  # a degree of longitude, next to one of latitude
        wide = int(km / DEGREE_KM / narrow) + 1
        return all(
            hypot((lon - x) * narrow, lat - y) * DEGREE_KM >= km
            for column in range(int(lon // 1) - wide, int(lon // 1) + wide + 1)
            for line in range(int(lat // 1) - 1, int(lat // 1) + 2)
            for x, y in kept.get((column, line), [])
        )

    for feature in cities["features"]:
        keep(feature["properties"]["LONGITUDE"], feature["properties"]["LATITUDE"])
    found = []
    for row in rows.splitlines():
        cell = row.split("\t")
        if cell[7] not in NO_TOWNS and int(cell[14]) >= TOWN_PEOPLE:
            found.append((-int(cell[14]), short(cell[1]), cell[3], float(cell[5]), float(cell[4])))
    out = []
    for people, name, others, lon, lat in sorted(found):
        if alone(lon, lat, APART_LARGE_KM if -people >= LARGE_PEOPLE else APART_KM):
            keep(lon, lat)
            one = f"{round(lon * 100)},{round(lat * 100)},{name},{greek_name(name, others)}"
            out.append(one.removesuffix(","))
    return ";".join(out)


def main(of_countries: str, of_cities: str, of_towns: str, app: str) -> None:
    path = Path(app)
    page = path.read_text(encoding="utf-8")
    both = [json.loads(Path(f).read_text(encoding="utf-8")) for f in (of_countries, of_cities)]
    for line, text in (
        ("COUNTRIES", countries(both[0])),
        ("CITIES", cities(both[1])),
        ("TOWNS", towns(Path(of_towns).read_text(encoding="utf-8"), both[1])),
    ):
        found = re.search(rf'^const {line} = ".*";$', page, flags=re.M)
        if not found:
            sys.exit(f"{app} has no line that begins with const {line} =")
        written = f"const {line} = {json.dumps(text, ensure_ascii=False)};"
        page = page[: found.start()] + written + page[found.end() :]
        print(f"{line}: {len(text.encode())} bytes")
    path.write_text(page, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    if len(sys.argv) != 5:
        sys.exit(__doc__)
    main(*sys.argv[1:])
