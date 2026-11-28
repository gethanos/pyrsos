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
    for name, kind in (("app.js", "text/javascript"), ("app.css", "text/css")):
        asset = api.http.get(f"/ui/{name}")
        assert asset.status_code == 200 and asset.headers["content-type"].startswith(kind)
    for name in ("index.html", "../store.py", "other.js"):
        assert api.http.get(f"/ui/{name}").status_code == 404
    api_reply = api.http.get("/api/v1/status")  # the API gets the same headers
    assert api_reply.status_code == 401 and "content-security-policy" in api_reply.headers


def test_the_interface_loads_nothing_from_elsewhere() -> None:
    ui = resources.files("pyrsos.gateway.ui")
    for name in ("index.html", "app.css", "app.js"):
        text = ui.joinpath(name).read_text(encoding="utf-8")
        assert not re.search(r"https?://", text), name  # no CDN, no fonts, no trackers
    script = ui.joinpath("app.js").read_text(encoding="utf-8")
    assert "localStorage" not in script and "innerHTML" not in script and "eval(" not in script
    assert "sessionStorage.setItem(TOKEN_KEY" in script


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_script_parses() -> None:
    path = Path(str(resources.files("pyrsos.gateway.ui").joinpath("app.js")))
    done = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_the_page_carries_its_own_help() -> None:
    page = resources.files("pyrsos.gateway.ui").joinpath("index.html").read_text(encoding="utf-8")
    for text in (
        "Getting started",
        "How this works",
        "Waiting to retry",
        "Signing out closes this page only",
    ):
        assert text in page


def test_the_interface_is_named_for_the_application_it_is() -> None:
    # The page is Pyrsos-IM, one application on Pyrsos, not the project itself.
    page = resources.files("pyrsos.gateway.ui").joinpath("index.html").read_text(encoding="utf-8")
    script = resources.files("pyrsos.gateway.ui").joinpath("app.js").read_text(encoding="utf-8")
    assert "<title>Pyrsos-IM</title>" in page and "</svg>Pyrsos-IM</span>" in page
    assert 'document.title = "Pyrsos-IM · " + s.callsign' in script
