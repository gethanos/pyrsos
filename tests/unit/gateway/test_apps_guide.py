# SPDX-License-Identifier: AGPL-3.0-or-later
"""The guide for the developers of apps says what the gateway does (decision 0168)."""

import re
from pathlib import Path

from pyrsos.gateway import apps
from pyrsos.gateway.airtime import ALLOWED_MS, WINDOW_MS
from pyrsos.gateway.appbox import boxed
from pyrsos.gateway.appfile import FILE_MAX, NAME_MAX, read_app
from pyrsos.gateway.store.sqlite import APP_ITEMS, APP_ITEMS_BYTES

ROOT = Path(__file__).parents[3]
GUIDE = (ROOT / "docs/apps.md").read_text(encoding="utf-8")
PAGE = (ROOT / "src/pyrsos/gateway/ui/apps.js").read_text(encoding="utf-8")


def smallest_app() -> bytes:
    [code] = re.findall(r"```html\n(.*?)```", GUIDE, re.S)
    return str(code).encode()


def named(heading: str) -> set[str]:
    """What the first column of the table under ``heading`` names."""
    table = GUIDE.split(heading, 1)[1].split("\n\n|", 1)[1].split("\n\n", 1)[0]
    rows = [row.split(" | ")[0] for row in table.splitlines()[2:]]
    return {name for row in rows for name in re.findall(r"`([a-z_0-9]+)`", row)}


def test_the_smallest_app_is_one() -> None:
    app = read_app(smallest_app())
    assert app.name == "Hello" and app.profile.profile_id == 0x9A41
    assert boxed(app.page)


def test_what_an_app_asks_and_is_told_is_all_there_is() -> None:
    asked = set(re.findall(r"^  async (\w+)\(open", PAGE, re.M))
    told = set(re.findall(r'tell: "(\w+)"', PAGE))
    assert named("## What an app asks") == asked
    assert named("## What an app is told") == told


def test_every_error_is_named() -> None:
    page = set(re.findall(r'(?:Error\(|error: |return |: )"([a-z]+_[a-z_]+)"', PAGE))
    page |= set(re.findall(r'Error\("([a-z]+)"\)', PAGE))
    source = Path(apps.__file__).read_text(encoding="utf-8")
    of_sending = set[str]()
    for method in ("send", "cancel", "estimate", "keep_item", "approve"):
        service = source.split(f"def {method}(", 1)[1].split("\n    def ", 1)[0]
        of_sending |= set(re.findall(r'AppRefused\("([a-z_]+)"\)', service))
    # The page answers not_understood before it asks, or asks the operator for the frequency.
    of_sending -= {"item_name", "frequency_not_known"}
    errors = named("## Errors")
    assert of_sending <= errors
    assert {e for e in page if e in errors} >= {"not_started", "not_understood", "record_size"}
    assert errors <= page | of_sending | {"refused"}


def test_every_reason_is_named() -> None:
    source = Path(apps.__file__).read_text(encoding="utf-8")
    reasons = set(re.findall(r'"not_sent", "([a-z_]+)"', source))
    reasons |= set(re.findall(r'"([a-z_]+)" if waiting.transfer else "airtime"', source))
    reasons.add("airtime")
    reasons |= {"status_1", "status_2", "status_3", "no_answer"}
    assert reasons == named("has a `reason`")


def test_the_limits_are_the_ones_of_the_code() -> None:
    assert "1 to 4,000 bytes" in GUIDE and apps.RECORD_MAX == 4_000
    assert "8 records of the app" in GUIDE and apps.WAITING_MAX == 8
    assert "at most 32 KiB" in GUIDE and apps.SETTINGS_MAX == 32 * 1024
    assert "at most 48,000 bytes" in GUIDE and apps.ITEM_MAX == 48_000 and "> 48_000" in PAGE
    assert "1,000 items and 2,000,000 bytes" in GUIDE
    assert (APP_ITEMS, APP_ITEMS_BYTES) == (1_000, 2_000_000)
    assert "for 30 seconds" in GUIDE and "AGAIN_MS = 30_000" in PAGE
    assert "at most 250,000 bytes" in GUIDE and apps.TRANSFER_MAX == 250_000
    assert "After 5 minutes of transmitting the radio rests for 1" in GUIDE
    assert (apps.WORK_MS, apps.REST_MS, apps.MARGIN) == (5 * 60_000, 60_000, 1.5)
    assert "at most 1 MB" in GUIDE and FILE_MAX == 1024 * 1024
    assert "at most 60 characters each" in GUIDE and NAME_MAX == 60
    assert "for 5 minutes in any 60" in GUIDE
    assert (ALLOWED_MS, WINDOW_MS) == (5 * 60_000, 60 * 60_000)


def test_its_links_lead_somewhere() -> None:
    for link in re.findall(r"\]\((?!http)([^)#]+)", GUIDE):
        assert (ROOT / "docs" / link).exists(), link
