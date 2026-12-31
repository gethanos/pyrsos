# SPDX-License-Identifier: AGPL-3.0-or-later
"""The names on the station map (decision 0171)."""

import json
import re

from tests.tools.test_coastlines import APP
from tools.apps.placenames import cities, countries


def country(name: str, greek: str, code: str, rank: int) -> dict[str, object]:
    return {
        "properties": {
            "NAME": name,
            "NAME_EL": greek,
            "ISO_A2_EH": code,
            "LABELRANK": rank,
            "LABEL_X": 21.726,
            "LABEL_Y": -39.493,
        }
    }


def city(name: str, greek: str, rank: int, people: int) -> dict[str, object]:
    return {
        "properties": {
            "NAME": name,
            "NAME_EL": greek,
            "SCALERANK": rank,
            "POP_MAX": people,
            "LONGITUDE": -77.01,
            "LATITUDE": 38.9,
        }
    }


def test_countries_with_a_code_the_most_important_first() -> None:
    features = [
        country("Greece", "Ελλάδα", "GR", 3),
        country("Nowhere", "Πουθενά", "-99", 1),
        country("China", "Λαϊκή Δημοκρατία της Κίνας", "CN", 2),
    ]
    assert countries({"features": features}) == ("2,217,-395,China,Κίνα;3,217,-395,Greece,Ελλάδα")


def test_cities_by_rank_and_people_with_short_names() -> None:
    features = [
        city("Small", "Μικρή", 1, 10),
        city("Washington,  D.C.", "Ουάσινγκτον (πόλη)", 1, 20),
        city("Big", "Μεγάλη", 0, 1),
    ]
    assert cities({"features": features}) == (
        "0,-770,389,Big,Μεγάλη;1,-770,389,Washington,Ουάσινγκτον;1,-770,389,Small,Μικρή"
    )


def test_the_app_has_the_names() -> None:
    page = APP.read_text(encoding="utf-8")
    for line, english, greek, at_least in (
        ("COUNTRIES", "Greece", "Ελλάδα", 230),
        ("CITIES", "Athens", "Αθήνα", 1_200),
    ):
        [text] = re.findall(rf"^const {line} = (\".*\");$", page, re.M)
        places = [place.split(",") for place in json.loads(text).split(";")]
        assert len(places) >= at_least and {len(p) for p in places} == {5}
        assert [english, greek] in [p[3:] for p in places]
        assert all(abs(int(lon)) <= 1800 and abs(int(lat)) <= 900 for _, lon, lat, *_ in places)
