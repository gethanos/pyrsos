# SPDX-License-Identifier: AGPL-3.0-or-later
"""The web interface in a real browser, against the running demo (T5.7).

Needs Playwright and a browser for it. CI installs both and sets
PYRSOS_REQUIRE_BROWSER, so that a missing one fails rather than skips;
elsewhere the tests are skipped without Playwright:

    uv sync --extra gateway --group browser && uv run playwright install chromium
    uv run pytest tests/e2e -q

With PYRSOS_BROWSER_CHANNEL=chrome they use an installed Chrome instead.
"""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

if os.environ.get("PYRSOS_REQUIRE_BROWSER"):
    import playwright.sync_api as sync_api  # CI: a missing Playwright fails
else:
    sync_api = pytest.importorskip("playwright.sync_api")


def launch(p: Any) -> Any:
    return p.chromium.launch(channel=os.environ.get("PYRSOS_BROWSER_CHANNEL") or None)


def sign_in(page: Any, port: int, token: str) -> None:
    page.goto(f"http://127.0.0.1:{port}/")
    page.fill("#token", token)
    page.click("#loginform button")
    page.locator("#stream.ok").wait_for(timeout=10_000)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def demo(tmp_path: Path):  # type: ignore[no-untyped-def]
    port = free_port()
    while True:  # two free ports in a row
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port + 1))
                break
            except OSError:
                port = free_port()
    log = tmp_path / "demo.log"
    root = Path(__file__).resolve().parents[2]
    env = {**os.environ, "PYTHONPATH": str(root / "src")}
    with log.open("w") as out:
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "pyrsos.demo",
                "--data",
                str(tmp_path / "data"),
                "--port",
                str(port),
            ],
            stdout=out,
            stderr=subprocess.STDOUT,
            env=env,
        )
    try:
        for _ in range(100):
            text = log.read_text()
            if text.count("token: ") == 2:
                break
            time.sleep(0.1)
        tokens = [
            line.split("token: ")[1].strip() for line in text.splitlines() if "token: " in line
        ]
        yield port, tokens
    finally:
        proc.terminate()
        proc.wait(10)


def test_two_operators_talk_through_the_interface(demo) -> None:  # type: ignore[no-untyped-def]
    port, (token_a, token_b) = demo
    errors: list[str] = []
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a = browser.new_page()
        a.on("pageerror", lambda e: errors.append(str(e)))
        a.goto(f"http://127.0.0.1:{port}/")
        a.fill("#token", token_a)
        a.click("#loginform button")
        a.locator("#stream.ok").wait_for(timeout=10_000)
        # Station information (decision 0068): heard, not yet reached, measured.
        a.locator("#stations li", has_text="DEMO2").wait_for(timeout=60_000)
        row = a.locator("#stations li", has_text="DEMO2").inner_text()
        assert "Heard" in row and "No two-way contact yet" in row and "SNR" in row
        a.fill("#connectpeer", "q9zz")
        a.click("#connectform button")
        a.locator("#stations li", has_text="Q9ZZ").locator(
            ".what", has_text="Never heard"
        ).wait_for(timeout=10_000)
        a.fill("#connectpeer", "demo2")
        a.click("#connectform button")
        a.locator("#stations li", has_text="Connected").wait_for(timeout=60_000)
        # Connecting opened the conversation, ready to type in (decision 0062).
        a.locator("#peer", has_text="DEMO2").wait_for(timeout=5_000)
        a.fill("#text", "Καλησπέρα από DEMO1. Copy?")
        a.click("#compose button[type=submit]")
        a.locator("#msgs li", has_text="Delivered").wait_for(timeout=60_000)
        b = browser.new_page()
        b.on("pageerror", lambda e: errors.append(str(e)))
        b.goto(f"http://127.0.0.1:{port + 1}/")
        b.fill("#token", token_b)
        b.click("#loginform button")
        b.locator("#stream.ok").wait_for(timeout=10_000)
        b.click("#peers li")
        b.locator("#msgs li", has_text="Copy?").wait_for(timeout=10_000)
        b.fill("#text", "Copy fine, 73")
        b.click("#compose button[type=submit]")
        a.locator("#msgs li", has_text="Copy fine").wait_for(timeout=60_000)
        assert "pyr_" not in str(a.context.storage_state())  # the token is in no lasting storage
        assert a.url == f"http://127.0.0.1:{port}/"  # and never in the address
        browser.close()
    assert errors == []
