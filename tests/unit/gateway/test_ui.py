# SPDX-License-Identifier: AGPL-3.0-or-later
"""The web interface as the gateway serves it (T5.7; decision 0059)."""

import re
import shutil
import subprocess
from importlib import resources
from pathlib import Path

import pytest

from tests.unit.gateway.test_api import Api


@pytest.fixture
def api(tmp_path: Path):  # type: ignore[no-untyped-def]
    a = Api(tmp_path)
    yield a
    a.store.close()


def test_the_interface_is_served_with_a_strict_policy(api: Api) -> None:
    page = api.http.get("/")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    csp = page.headers["content-security-policy"]
    for rule in (
        "default-src 'none'",
        "script-src 'self'",
        "connect-src 'self'",
        "frame-ancestors 'none'",
    ):
        assert rule in csp
    assert page.headers["x-content-type-options"] == "nosniff"
    assert page.headers["referrer-policy"] == "no-referrer"
    for name, kind in (
        ("app.js", "text/javascript"),
        ("language.js", "text/javascript"),
        ("text-el.js", "text/javascript"),
        ("app.css", "text/css"),
    ):
        asset = api.http.get(f"/ui/{name}")
        assert asset.status_code == 200 and asset.headers["content-type"].startswith(kind)
    for name in ("index.html", "../store.py", "other.js"):
        assert api.http.get(f"/ui/{name}").status_code == 404
    api_reply = api.http.get("/api/v1/status")  # the API gets the same headers
    assert api_reply.status_code == 401 and "content-security-policy" in api_reply.headers


def test_the_interface_loads_nothing_from_elsewhere() -> None:
    ui = resources.files("pyrsos.gateway.ui")
    for name in ("index.html", "app.css", "app.js", "language.js", "text-el.js"):
        text = ui.joinpath(name).read_text(encoding="utf-8")
        assert not re.search(r"https?://", text), name  # no CDN, no fonts, no trackers
    script = ui.joinpath("app.js").read_text(encoding="utf-8")
    assert "innerHTML" not in script and "eval(" not in script
    # In the browser's lasting store: the token of a device that stays signed in.
    assert script.count("localStorage") == 1 and "return use(localStorage);" in script
    assert re.findall(r"kept\.\w+\((\w+)", script) == ["TOKEN_KEY"] * 3
    language = ui.joinpath("language.js").read_text(encoding="utf-8")  # it keeps the language only
    assert re.findall(r"localStorage\.\w+\((\w+)", language) == ["LANGUAGE_KEY"] * 2
    assert "innerHTML" not in language and "eval(" not in language


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("name", ["app.js", "language.js", "text-el.js"])
def test_the_script_parses(name: str) -> None:
    path = Path(str(resources.files("pyrsos.gateway.ui").joinpath(name)))
    done = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_no_two_functions_of_the_page_have_one_name() -> None:
    """The later one would take the place of the other without a word."""
    ui = resources.files("pyrsos.gateway.ui")
    text = "\n".join(ui.joinpath(n).read_text("utf-8") for n in ("language.js", "app.js"))
    names = re.findall(r"^(?:async )?function (\w+)", text, flags=re.M)
    assert len(names) > 100 and sorted(names) == sorted(set(names))


def test_the_page_carries_its_own_help() -> None:
    page = resources.files("pyrsos.gateway.ui").joinpath("index.html").read_text(encoding="utf-8")
    for text in (
        "Getting started",
        "How this works",
        "Waiting to retry",
        "Signing out closes this page only",
    ):
        assert text in page


def test_the_interface_is_named_for_what_it_serves() -> None:
    # Pyrsos-IM in the demo, two stations talking through the simulator; the Pyrsos
    # gateway on a real radio and in setup mode, where the page is the station's
    # own. The demo's footer and help line are not shown on a real station.
    page = resources.files("pyrsos.gateway.ui").joinpath("index.html").read_text(encoding="utf-8")
    script = resources.files("pyrsos.gateway.ui").joinpath("app.js").read_text(encoding="utf-8")
    assert "<title>Pyrsos-IM</title>" in page and '<span id="brandname">Pyrsos-IM</span>' in page
    assert 'named(s.radio === "sim" ? "Pyrsos-IM" : "Pyrsos gateway", s.callsign)' in script
    assert script.count('named("Pyrsos gateway setup", "")') == 2  # the claim and setup
    assert '$("helpdemo").hidden = !demo' in script
