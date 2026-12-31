# SPDX-License-Identifier: AGPL-3.0-or-later
"""The names of countries and cities in the app with the map (decision 0171).

    python tools/apps/placenames.py ne_50m_admin_0_countries.geojson \\
        ne_50m_populated_places.geojson src/pyrsos/gateway/stationapps/station-map.html

reads two files of Natural Earth 5.1.2, which is in the public domain (``geojson/`` of the
repository ``natural-earth-vector``), and writes them into the lines of the app that begin with
``const COUNTRIES =`` and ``const CITIES =``. A country is named if it has a code in ISO 3166.

A text is ``rank,longitude,latitude,English,Greek`` for each place, in tenths of a degree,
with ``;`` between two places and the most important first.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

# Natural Earth has the formal names of these in Greek, and a map needs the short ones.
SHORT = {
    "China": "Κίνα",
    "Dem. Rep. Congo": "Λ.Δ. Κονγκό",
    "Guatemala City": "Γουατεμάλα",
    "Ireland": "Ιρλανδία",
    "Taiwan": "Ταϊβάν",
    "United States of America": "ΗΠΑ",
}


def short(name: str) -> str:
    """Without what follows a comma or stands in brackets, as in ``Washington, D.C.``"""
    return " ".join(re.sub(r"[,;(].*", "", name).split())


def place(rank: int, lon: float, lat: float, english: str, greek: str) -> str:
    english = short(english)
    greek = SHORT.get(english, short(greek))
    return f"{rank},{round(lon * 10)},{round(lat * 10)},{english},{greek}"


def countries(collection: dict[str, Any]) -> str:
    named = [f["properties"] for f in collection["features"]]
    named = [p for p in named if re.fullmatch("[A-Z]{2}", p["ISO_A2_EH"])]
    named.sort(key=lambda p: (p["LABELRANK"], p["NAME"]))
    return ";".join(
        place(p["LABELRANK"], p["LABEL_X"], p["LABEL_Y"], p["NAME"], p["NAME_EL"]) for p in named
    )


def cities(collection: dict[str, Any]) -> str:
    named = [f["properties"] for f in collection["features"]]
    named.sort(key=lambda p: (p["SCALERANK"], -p["POP_MAX"], p["NAME"]))
    return ";".join(
        place(p["SCALERANK"], p["LONGITUDE"], p["LATITUDE"], p["NAME"], p["NAME_EL"]) for p in named
    )


def main(of_countries: str, of_cities: str, app: str) -> None:
    path = Path(app)
    page = path.read_text(encoding="utf-8")
    for line, names, source in (
        ("COUNTRIES", countries, of_countries),
        ("CITIES", cities, of_cities),
    ):
        text = names(json.loads(Path(source).read_text(encoding="utf-8")))
        found = re.search(rf'^const {line} = ".*";$', page, flags=re.M)
        if not found:
            sys.exit(f"{app} has no line that begins with const {line} =")
        written = f"const {line} = {json.dumps(text, ensure_ascii=False)};"
        page = page[: found.start()] + written + page[found.end() :]
        print(f"{line}: {len(text.encode())} bytes")
    path.write_text(page, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    main(*sys.argv[1:])
