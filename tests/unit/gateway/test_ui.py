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
        "frame-src 'self'",
        "frame-ancestors 'none'",
    ):
        assert rule in csp
    assert page.headers["x-content-type-options"] == "nosniff"
    assert page.headers["referrer-policy"] == "no-referrer"
    for name, kind in (
        ("app.js", "text/javascript"),
        ("apps.js", "text/javascript"),
        ("language.js", "text/javascript"),
        ("text-el.js", "text/javascript"),
        ("text-es.js", "text/javascript"),
        ("app.css", "text/css"),
        ("plex-sans-greek-400.woff2", "font/woff2"),
    ):
        asset = api.http.get(f"/ui/{name}")
        assert asset.status_code == 200 and asset.headers["content-type"].startswith(kind)
    for name in ("index.html", "../store.py", "other.js"):
        assert api.http.get(f"/ui/{name}").status_code == 404
    api_reply = api.http.get("/api/v1/status")  # the API gets the same headers
    assert api_reply.status_code == 401 and "content-security-policy" in api_reply.headers


def test_the_page_brings_its_fonts(api: Api) -> None:
    """Every one that the style names is served, and no other is in the package; the browser
    keeps them, and the page itself never."""
    ui = resources.files("pyrsos.gateway.ui")
    named = re.findall(r"url\(([^)]+)\)", ui.joinpath("app.css").read_text(encoding="utf-8"))
    assert sorted(named) == sorted(f.name for f in ui.iterdir() if f.name.endswith(".woff2"))
    for name in named:
        font = api.http.get(f"/ui/{name}")
        assert font.status_code == 200 and font.content.startswith(b"wOF2")
        assert font.headers["cache-control"] == "max-age=604800"
    assert api.http.get("/ui/app.css").headers["cache-control"] == "no-store"
    assert "font-src 'self'" in api.http.get("/").headers["content-security-policy"]
    assert "SIL OPEN FONT LICENSE" in ui.joinpath("FONTS-LICENSE.txt").read_text(encoding="utf-8")


def test_the_interface_loads_nothing_from_elsewhere() -> None:
    ui = resources.files("pyrsos.gateway.ui")
    for name in (
        "index.html",
        "app.css",
        "app.js",
        "apps.js",
        "language.js",
        "text-el.js",
        "text-es.js",
    ):
        text = ui.joinpath(name).read_text(encoding="utf-8")
        assert not re.search(r"https?://", text), name  # no CDN, no fonts, no trackers
    script = ui.joinpath("app.js").read_text(encoding="utf-8")
    assert "innerHTML" not in script and "eval(" not in script
    # In the browser's lasting store: the token of a device that stays signed in.
    assert script.count("localStorage") == 1 and "return use(localStorage);" in script
    assert re.findall(r"kept\.\w+\((\w+)", script) == ["TOKEN_KEY"] * 3
    language = ui.joinpath("language.js").read_text(encoding="utf-8")  # it keeps the language only
    assert re.findall(r"localStorage\.\w+\((\w+)", language) == ["LANGUAGE_KEY"] * 2
    apps = ui.joinpath("apps.js").read_text(encoding="utf-8")
    for other in (language, apps):
        assert "innerHTML" not in other and "eval(" not in other
    assert "localStorage" not in apps and "token()" not in apps  # an app never sees either


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("name", ["app.js", "apps.js", "language.js", "text-el.js", "text-es.js"])
def test_the_script_parses(name: str) -> None:
    path = Path(str(resources.files("pyrsos.gateway.ui").joinpath(name)))
    done = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_no_two_functions_of_the_page_have_one_name() -> None:
    """The later one would take the place of the other without a word."""
    ui = resources.files("pyrsos.gateway.ui")
    text = "\n".join(
        ui.joinpath(n).read_text("utf-8") for n in ("language.js", "app.js", "apps.js")
    )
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
    # The page is the gateway's, in the demo too; there the footer and a line of the help say
    # that nothing is transmitted.
    page = resources.files("pyrsos.gateway.ui").joinpath("index.html").read_text(encoding="utf-8")
    script = resources.files("pyrsos.gateway.ui").joinpath("app.js").read_text(encoding="utf-8")
    assert "<title>Pyrsos gateway</title>" in page
    assert '<span id="brandname">Pyrsos gateway</span>' in page
    assert 'named("Pyrsos gateway", s.callsign, s.radio === "sim")' in script
    assert script.count('named("Pyrsos gateway setup", "", false)') == 2  # with and without it
    assert '$("helpdemo").hidden = !demo' in script
