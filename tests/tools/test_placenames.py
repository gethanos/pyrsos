# SPDX-License-Identifier: AGPL-3.0-or-later
"""The names on the station map (decision 0171)."""

import json
import re

from tests.tools.test_coastlines import APP
from tools.apps.placenames import cities, countries, greek_name, towns


def country(name: str, greek: str, spanish: str, code: str, rank: int) -> dict[str, object]:
    return {
        "properties": {
            "NAME": name,
            "NAME_EL": greek,
            "NAME_ES": spanish,
            "ISO_A2_EH": code,
            "LABELRANK": rank,
            "LABEL_X": 21.726,
            "LABEL_Y": -39.493,
        }
    }


def city(name: str, greek: str, spanish: str, rank: int, people: int) -> dict[str, object]:
    return {
        "properties": {
            "NAME": name,
            "NAME_EL": greek,
            "NAME_ES": spanish,
            "SCALERANK": rank,
            "POP_MAX": people,
            "LONGITUDE": -77.01,
            "LATITUDE": 38.9,
        }
    }


def test_countries_with_a_code_the_most_important_first() -> None:
    features = [
        country("Greece", "Ελλάδα", "Grecia", "GR", 3),
        country("Nowhere", "Πουθενά", "Nada", "-99", 1),
        country("China", "Λαϊκή Δημοκρατία της Κίνας", "República Popular China", "CN", 2),
    ]
    assert countries({"features": features}) == (
        "2,2173,-3949,China,Κίνα;3,2173,-3949,Greece,Ελλάδα,Grecia"
    )


def test_cities_by_rank_and_people_with_short_names() -> None:
    features = [
        city("Small", "Μικρή", "Small", 1, 10),
        city("Washington,  D.C.", "Ουάσινγκτον (πόλη)", "Washington D. C.", 1, 20),
        city("Big", "Μεγάλη", "Grande", 0, 1),
    ]
    assert cities({"features": features}) == (
        "0,-7701,3890,Big,Μεγάλη,Grande;1,-7701,3890,Washington,Ουάσινγκτον,Washington D. C.;"
        "1,-7701,3890,Small,Μικρή"
    )


def town(name: str, lon: float, people: int, kind: str = "PPL", others: str = "") -> str:
    cells = [""] * 19
    cells[1], cells[3], cells[4], cells[5] = name, others, "0", str(lon)
    cells[7], cells[14] = kind, str(people)
    return "\t".join(cells)


def test_towns_the_largest_first_and_some_everywhere() -> None:
    capital = city("Capital", "Πρωτεύουσα", "Capital", 0, 1)
    capital["properties"] |= {"LONGITUDE": 10.0, "LATITUDE": 0.0}  # type: ignore[operator]
    rows = [
        town("Village", 30.0, 1_999),
        town("Small", 20.2, 3_000),  # 22 km from Large
        town("Far", 20.3, 3_000, others="Far,Φαρ,Φάρ"),
        town("Large", 20.0, 50_000),
        town("Next to it", 20.1, 30_000),  # 11 km
        town("In it", 20.11, 90_000, "PPLX"),
        town("Of the capital", 10.01, 900_000),
        town("Dateline", -179.95, 5_000),
    ]
    assert towns("\n".join(rows), {"features": [capital]}) == (
        "2000,0,Large;2010,0,Next to it;-17995,0,Dateline"
    )
    assert towns(rows[2], {"features": []}) == "2030,0,Far,Φάρ"


def test_the_greek_name_in_use() -> None:
    for name, others, greek in (
        ("Kozáni", "Kozani,Κοζάνη,Козани", "Κοζάνη"),
        ("Náxos", "Νάξος,Χώρα,Χώρα Νάξου", "Νάξος"),
        ("Spárti", "Λακεδαιμων,Σπάρτη,Σπαρτη", "Σπάρτη"),
        ("Andros", "Άνδρος,ΑΝΔΡΟΥ", "Άνδρος"),
        ("Plön", "Ploen,Плён", ""),
    ):
        assert greek_name(name, others) == greek


def test_the_app_has_the_names() -> None:
    page = APP.read_text(encoding="utf-8")
    for line, english, greek, spanish, at_least in (
        ("COUNTRIES", "Greece", "Ελλάδα", "Grecia", 230),
        ("CITIES", "Athens", "Αθήνα", "Atenas", 1_200),
    ):
        [text] = re.findall(rf"^const {line} = (\".*\");$", page, re.M)
        places = [place.split(",") for place in json.loads(text).split(";")]
        assert len(places) >= at_least and {len(p) for p in places} == {5, 6}
        assert [english, greek, spanish] in [p[3:] for p in places]
        assert all(abs(int(lon)) <= 18000 and abs(int(lat)) <= 9000 for _, lon, lat, *_ in places)
    [text] = re.findall(r"^const TOWNS = (\".*\");$", page, re.M)
    places = [place.split(",") for place in json.loads(text).split(";")]
    assert len(places) > 20_000 and {len(p) for p in places} == {3, 4}
    assert ["Kozáni", "Κοζάνη"] in [p[2:] for p in places]
    assert all(abs(int(lon)) <= 18000 and abs(int(lat)) <= 9000 for lon, lat, *_ in places)
