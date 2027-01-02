# SPDX-License-Identifier: AGPL-3.0-or-later
"""The web interface in a real browser, against the running demo (T5.7).

Needs Playwright and a browser for it. CI installs both and sets
PYRSOS_REQUIRE_BROWSER, so that a missing one fails rather than skips;
elsewhere the tests are skipped without Playwright, or when its browser
cannot be launched (installed with Playwright but never downloaded):

    uv sync --extra gateway --group browser && uv run playwright install chromium
    uv run pytest tests/e2e -q

With PYRSOS_BROWSER_CHANNEL=chrome they use an installed Chrome instead.
"""

import json
import os
import re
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
    """Chromium, or the channel PYRSOS_BROWSER_CHANNEL names. One that cannot be
    launched skips the test, unless PYRSOS_REQUIRE_BROWSER asks for a failure."""
    try:
        return p.chromium.launch(channel=os.environ.get("PYRSOS_BROWSER_CHANNEL") or None)
    except sync_api.Error as e:
        if os.environ.get("PYRSOS_REQUIRE_BROWSER"):
            raise
        pytest.skip(f"no browser to launch: {str(e).splitlines()[0]}")


def sign_in(page: Any, port: int) -> None:
    """On the gateway's own computer, by itself (decision 0145)."""
    page.goto(f"http://127.0.0.1:{port}/")
    page.locator("#stream.ok").wait_for(state="attached", timeout=10_000)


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


def test_an_untested_system_asks_before_it_transmits(demo) -> None:  # type: ignore[no-untyped-def]
    # Decision 0182. The demo has no radio, so the browser's answers stand for a Mac's.
    port, _ = demo
    allowed = False

    def status(route: Any) -> None:
        answer = route.fetch()
        said = {} if allowed else {"transmit": "not_confirmed", "unconfirmed": True}
        route.fulfill(response=answer, json={**answer.json(), **said})

    def allow(route: Any) -> None:
        nonlocal allowed
        allowed = True
        route.fulfill(json={"transmit": "ok"})

    with sync_api.sync_playwright() as p:
        browser = launch(p)
        page = browser.new_page()
        page.route("**/api/v1/status", status)
        page.route("**/api/v1/radio/confirm-untested", allow)
        sign_in(page, port)
        page.locator("#untested[open]").wait_for(timeout=10_000)
        assert "has not been tested with a radio on a Mac" in page.inner_text("#untested")
        page.keyboard.press("Enter")  # allows nothing by accident
        assert not allowed
        assert "blocked" in page.inner_text("#transmit")
        page.click("#statusbutton")  # Status asks again
        page.locator("#status[open]").wait_for(timeout=10_000)
        assert page.is_hidden("#recoverbutton")
        page.click("#untestedbutton")
        page.click("#untestedyes")
        page.locator("#transmit", has_text="Transmit ready").wait_for(timeout=10_000)
        assert page.is_hidden("#untested") and page.is_hidden("#untestedbutton")
        page.reload()
        page.locator("#stream.ok").wait_for(state="attached", timeout=10_000)
        assert page.is_hidden("#untested")
        browser.close()


def test_two_operators_talk_through_the_interface(demo) -> None:  # type: ignore[no-untyped-def]
    port, _ = demo
    errors: list[str] = []
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a = browser.new_page()
        a.on("pageerror", lambda e: errors.append(str(e)))
        sign_in(a, port)
        assert a.is_hidden("#login") and a.is_hidden("#signout")
        assert a.is_hidden("#stream")  # all is well: the header does not say so
        # The demo has the station's own page, and says at its foot that it is one.
        assert a.inner_text("#brandname") == "Pyrsos gateway"
        assert a.title() == "Pyrsos gateway · DEMO1"
        assert "Simulation" in a.inner_text("#foot")
        assert a.is_hidden("#nomodem")  # the demo has a modem: messaging is offered
        assert a.is_hidden("#beaconing")  # no radio that would transmit by itself
        assert a.is_hidden("#stopbutton")  # no real radio to stop
        a.click("#statusbutton")
        a.locator("#status[open]").wait_for(timeout=10_000)  # filled from the gateway first
        assert "Simulated: nothing is transmitted" in a.inner_text("#statuslist")
        assert "Modem\nReady" in a.inner_text("#statuslist")
        a.click("#statusclose")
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
        sign_in(b, port + 1)
        b.click("#peers li")
        b.locator("#msgs li", has_text="Copy?").wait_for(timeout=10_000)
        b.fill("#text", "Copy fine, 73")
        b.click("#compose button[type=submit]")
        a.locator("#msgs li", has_text="Copy fine").wait_for(timeout=60_000)
        assert "pyr_" not in str(a.context.storage_state())  # the token is in no lasting storage
        assert a.url == f"http://127.0.0.1:{port}/"  # and never in the address
        browser.close()
    assert errors == []


@pytest.mark.timeout(600)  # eight messages over the simulated channel, one after another
def test_another_device_signs_in_with_a_token_made_here(demo) -> None:  # type: ignore[no-untyped-def]
    port, _ = demo
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        here = browser.new_page()
        sign_in(here, port)
        here.click("#statusbutton")
        here.locator("#status[open]").wait_for(timeout=10_000)
        here.click("#statusadvanced summary")
        # The demo has no levels.
        here.click("#devicestab")
        assert here.is_hidden("#levelstab") and here.is_hidden("#networkrow")
        assert "this computer only" in here.inner_text("#networktext")
        here.fill("#devicename", "phone")
        here.click("#deviceform button")
        here.locator("#devicetoken").wait_for(timeout=10_000)
        token = here.inner_text("#devicetokenvalue")
        here.click("#statusclose")
        here.locator("#devicetokenvalue", has_text="pyr_").wait_for(state="detached")

        # The gateway tells another device that it is not on its computer.
        away = browser.new_context()
        away.route("**/api/v1/local", lambda route: route.fulfill(status=403, json={}))
        device = away.new_page()
        device.goto(f"http://127.0.0.1:{port}/")
        device.locator("#login").wait_for(timeout=10_000)
        device.fill("#token", token)
        device.click("#loginform button")
        device.locator("#stream.ok").wait_for(state="attached", timeout=10_000)
        assert device.is_visible("#signout")
        device.close()
        device = away.new_page()  # opened again, it is still signed in
        sign_in(device, port)

        here.click("#statusbutton")
        here.locator("#devices li", has_text="phone").locator("button").click(timeout=10_000)
        here.locator("#deviceresult", has_text="phone is signed out").wait_for(timeout=10_000)
        device.locator("#loginerror", has_text="not valid any more").wait_for(timeout=10_000)
        device.reload()
        device.locator("#login").wait_for(timeout=10_000)

        # Without the box, a token is the tab's only.
        here.fill("#devicename", "phone")
        here.click("#deviceform button")
        here.locator("#devicetoken").wait_for(timeout=10_000)
        device.uncheck("#staysignedin")
        device.fill("#token", here.inner_text("#devicetokenvalue"))
        device.click("#loginform button")
        device.locator("#stream.ok").wait_for(state="attached", timeout=10_000)
        assert "pyr_" not in str(away.storage_state())
        browser.close()


def test_the_interface_walks_every_page_of_the_messages(demo) -> None:  # type: ignore[no-untyped-def]
    # Decision 0081: the API answers a page of each list at a time, and the interface
    # walks the inbox's and the outbox's pages, each until it ends, and shows every
    # message in order. Pages of two messages make both lists span several pages.
    port, _ = demo
    errors: list[str] = []
    asked: list[str] = []

    def two_per_page(route: Any) -> None:
        url = route.request.url
        if route.request.method == "GET":
            url += ("&" if "?" in url else "?") + "limit=2"
            asked.append(url)
        route.continue_(url=url)

    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a = browser.new_page()
        a.on("pageerror", lambda e: errors.append(str(e)))
        a.route("**/api/v1/messages*", two_per_page)
        sign_in(a, port)
        a.locator("#stations li", has_text="DEMO2").wait_for(timeout=60_000)
        a.fill("#connectpeer", "demo2")
        a.click("#connectform button")
        a.locator("#peer", has_text="DEMO2").wait_for(timeout=60_000)
        sent = [f"Out {n}" for n in range(1, 6)]
        for text in sent:
            a.fill("#text", text)
            a.click("#compose button[type=submit]")
        for text in sent:
            a.locator("#msgs li", has_text=text).locator(".st", has_text="Delivered").wait_for(
                timeout=120_000
            )
        b = browser.new_page()
        b.on("pageerror", lambda e: errors.append(str(e)))
        sign_in(b, port + 1)
        b.click("#peers li")
        received = [f"In {n}" for n in range(1, 4)]
        for text in received:
            b.fill("#text", text)
            b.click("#compose button[type=submit]")
        for text in received:
            a.locator("#msgs li", has_text=text).wait_for(timeout=120_000)
        a.reload()  # a fresh page reads every list again, page by page; the tab stays signed in
        a.locator("#stream.ok").wait_for(state="attached", timeout=10_000)
        a.click("#peers li")
        a.locator("#msgs li", has_text="In 3").wait_for(timeout=10_000)
        shown = a.locator("#msgs li").all_inner_texts()
        for text in sent + received:
            assert sum(text in line for line in shown) == 1, (text, shown)
        order = [next(i for i, line in enumerate(shown) if text in line) for text in sent]
        assert order == sorted(order)  # the outbox in the order it was written
        assert any("outbox_before=" in url for url in asked)  # the outbox took pages
        assert any("inbox_before=" in url for url in asked)  # and so did the inbox
        browser.close()
    assert errors == []


def test_a_send_the_store_failed_goes_again_with_the_same_key(demo) -> None:  # type: ignore[no-untyped-def]
    # Decision 0093: a submission answered store_unavailable may be stored already.
    # Here the gateway stores it and the answer says the store failed; sending again
    # uses the same Idempotency-Key, so the message is queued once.
    port, _ = demo
    errors: list[str] = []
    keys: list[str] = []

    def first_answer_fails(route: Any) -> None:
        if route.request.method != "POST":
            route.continue_()
            return
        keys.append(route.request.headers["idempotency-key"])
        if len(keys) == 1:
            route.fetch()  # the gateway stores the message
            route.fulfill(status=503, json={"detail": "store_unavailable"})
        else:
            route.continue_()

    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a = browser.new_page()
        a.on("pageerror", lambda e: errors.append(str(e)))
        a.route("**/api/v1/messages*", first_answer_fails)
        sign_in(a, port)
        a.click("#newmsg")
        a.fill("#to", "DEMO2")
        a.fill("#text", "QRV?")
        a.click("#compose button[type=submit]")
        a.locator("#senderror", has_text="will not be sent twice").wait_for(timeout=10_000)
        assert a.input_value("#text") == "QRV?"  # nothing typed is lost
        a.click("#compose button[type=submit]")
        a.locator("#peer", has_text="DEMO2").wait_for(timeout=10_000)
        a.locator("#msgs li", has_text="QRV?").wait_for(timeout=10_000)
        a.reload()
        a.locator("#stream.ok").wait_for(state="attached", timeout=10_000)
        a.click("#peers li")
        a.locator("#msgs li", has_text="QRV?").wait_for(timeout=10_000)
        assert len(keys) == 2 and keys[0] == keys[1]
        assert sum("QRV?" in line for line in a.locator("#msgs li").all_inner_texts()) == 1
        browser.close()
    assert errors == []


class NoBrowser:
    """Playwright installed, its browser never downloaded."""

    class chromium:  # noqa: N801  (as Playwright names it)
        @staticmethod
        def launch(channel: str | None) -> Any:
            raise sync_api.Error("BrowserType.launch: Executable doesn't exist at /x\nrun it")


def test_the_operator_sees_the_pause_and_chooses_the_frequency(demo) -> None:  # type: ignore[no-untyped-def]
    # Decision 0119, with the answers of a gateway on a real radio in place of the demo's.
    port, _ = demo
    radio = {"kind": "rigctld", "dial_hz": 5_351_500, "works_on_hz": 14_113_000, "paused": True}
    posted: list[Any] = []

    def changed(route: Any) -> None:
        answer = route.fetch()
        real = {"radio": "rigctld"} if route.request.url.endswith("/status") else radio
        route.fulfill(json={**answer.json(), "paused": radio["paused"], **real})

    def use(route: Any) -> None:
        posted.append(route.request.post_data_json)
        if not posted[-1]["end_sessions"]:
            route.fulfill(status=409, json={"detail": "session_active"})
            return
        radio.update(works_on_hz=5_351_500, paused=False)
        route.fulfill(json={"works_on_hz": 5_351_500, "sessions_ended": 1})

    backs: list[Any] = []

    def back(route: Any) -> None:
        backs.append(route.request.post_data)
        if len(backs) == 1:
            route.fulfill(status=409, json={"detail": "frequency_refused"})
            return
        radio.update(dial_hz=14_113_000, paused=False)
        route.fulfill(json={"dial_hz": 14_113_000, "mode": "PKTUSB", "paused": False})

    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a = browser.new_page()
        errors: list[str] = []
        a.on("pageerror", lambda e: errors.append(str(e)))
        for path in ("status", "radio"):
            a.route(f"**/api/v1/{path}", changed)
        a.route("**/api/v1/radio/use-frequency", use)
        a.route("**/api/v1/radio/back", back)
        sign_in(a, port)
        assert a.inner_text("#transmit") == "Paused"
        assert "the dial is at 5351.5 kHz. Set it back to 14113.0 kHz" in a.inner_text(
            "#bandresult"
        )
        assert a.is_hidden("#endbutton")
        a.locator("#backbutton", has_text="Back to 14113.0 kHz").click()
        a.locator("#bandresult", has_text="did not go to that frequency").wait_for(timeout=10_000)
        a.locator("#backbutton").click()
        a.locator("#transmit", has_text="Transmit ready").wait_for(timeout=10_000)
        a.locator("#backbutton").wait_for(state="hidden", timeout=10_000)
        assert len(backs) == 2
        radio.update(dial_hz=5_351_500, paused=True)
        a.reload()
        a.locator("#transmit", has_text="Paused").wait_for(timeout=10_000)
        a.click("#usebutton")  # a session is open: the page asks first
        a.locator("#endbutton").wait_for(timeout=10_000)
        assert "A session is open here" in a.inner_text("#bandresult")
        a.click("#endbutton")
        a.locator("#transmit", has_text="Transmit ready").wait_for(timeout=10_000)
        a.locator("#band option:checked", has_text="Custom:").wait_for(state="attached")
        assert a.input_value("#customkhz") == "5351.5"
        assert a.is_hidden("#usebutton") and a.is_hidden("#endbutton")
        a.click("#statusbutton")
        a.locator("#status[open]").wait_for(timeout=10_000)
        shown = a.inner_text("#statuslist")
        assert "Pyrsos works on 5351.5 kHz" in shown and "Transmit\nReady" in shown
        assert a.is_hidden("#recoverbutton")  # no fault
        assert posted == [{"end_sessions": False}, {"end_sessions": True}] and not errors
        browser.close()


def test_the_operator_works_on_a_frequency_of_his_own(demo) -> None:  # type: ignore[no-untyped-def]
    # Typed, or as it is on the radio; and nobody sends him back to a band (decision 0119).
    port, _ = demo
    radio: dict[str, Any] = {"kind": "rigctld", "dial_hz": 14_113_000, "works_on_hz": 14_113_000}
    radio.update(paused=False, mode="PKTUSB", works_in="PKTUSB", mode_fits=True)
    posted: list[Any] = []

    def changed(route: Any) -> None:
        answer = route.fetch()
        real = {"radio": "rigctld"} if route.request.url.endswith("/status") else radio
        route.fulfill(json={**answer.json(), "paused": radio["paused"], **real})

    def use(route: Any) -> None:
        posted.append(route.request.post_data_json.get("frequency_hz"))
        if posted[-1] == 999_000_000:
            route.fulfill(status=409, json={"detail": "frequency_refused"})
            return
        hz = posted[-1] or radio["dial_hz"]
        radio.update(dial_hz=hz, works_on_hz=hz, paused=False)
        route.fulfill(json={"works_on_hz": hz, "sessions_ended": 0})

    def turn(page: Any, hz: int) -> None:
        radio.update(dial_hz=hz, paused=hz != radio["works_on_hz"])
        page.evaluate("reloadAll()")

    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a = browser.new_page(viewport={"width": 400, "height": 800})
        errors: list[str] = []
        a.on("pageerror", lambda e: errors.append(str(e)))
        for path in ("status", "radio"):
            a.route(f"**/api/v1/{path}", changed)
        a.route("**/api/v1/radio/use-frequency", use)
        sign_in(a, port)
        a.locator("#band option:checked", has_text="20 m").wait_for(state="attached")
        assert a.is_hidden("#customform")
        a.select_option("#band", "custom")
        a.locator("#customform").wait_for(timeout=10_000)
        assert posted == [] and a.input_value("#customkhz") == "14113"
        # The dial is read while nothing is typed, and no way back is offered.
        turn(a, 5_351_500)
        a.locator("#bandresult", has_text="the dial is at 5351.5 kHz.").wait_for(timeout=10_000)
        assert a.input_value("#customkhz") == "5351.5" and a.is_hidden("#backbutton")
        assert "Set it back" not in a.inner_text("#bandresult")
        a.click("#usebutton")
        a.locator("#transmit", has_text="Transmit ready").wait_for(timeout=10_000)
        assert posted == [None] and a.input_value("#band") == "custom"
        a.locator("#usebutton").wait_for(state="hidden", timeout=10_000)
        assert a.is_visible("#customform") and a.is_hidden("#backbutton")
        turn(a, 5_360_000)
        a.locator("#bandresult", has_text="the dial is at 5360.0 kHz.").wait_for(timeout=10_000)
        assert a.is_hidden("#backbutton") and a.is_visible("#usebutton")
        # What he types stays his until it is set, also outside the bands.
        a.fill("#customkhz", "999000")
        turn(a, 5_351_500)
        a.locator("#usebutton").wait_for(state="hidden", timeout=10_000)
        assert a.input_value("#customkhz") == "999000"
        a.click("#customset")
        a.locator("#bandresult", has_text="did not go to that frequency").wait_for(timeout=10_000)
        assert a.input_value("#customkhz") == "999000"
        a.fill("#customkhz", "13560.5")
        a.press("#customkhz", "Enter")
        a.wait_for_function("document.getElementById('customkhz').value === '13560.5'")
        a.locator("#transmit", has_text="Transmit ready").wait_for(timeout=10_000)
        assert posted == [None, 999_000_000, 13_560_500]
        # A band again: then the way back is offered as before.
        a.select_option("#band", "40 m")
        a.locator("#customform").wait_for(state="hidden", timeout=10_000)
        turn(a, 7_000_000)
        a.locator("#backbutton", has_text="Back to").wait_for(timeout=10_000)
        assert a.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()
    assert errors == []


def test_the_operator_pauses_and_the_page_waits_for_the_burst(demo) -> None:  # type: ignore[no-untyped-def]
    # Decision 0130, with the answers of a gateway on a real radio in place of the demo's:
    # the page says Paused only once the gateway has answered.
    port, _ = demo
    now = {"paused": False, "paused_by_operator": False}
    waiting: list[Any] = []

    def status(route: Any) -> None:
        route.fulfill(json={**route.fetch().json(), "radio": "rigctld", **now})

    def go_on(route: Any) -> None:
        now.update(paused=False, paused_by_operator=False)
        route.fulfill(json={"paused_by_operator": False, "transmit": "ok"})

    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a = browser.new_page(viewport={"width": 400, "height": 800})
        errors: list[str] = []
        a.on("pageerror", lambda e: errors.append(str(e)))
        a.route("**/api/v1/status", status)
        a.route("**/api/v1/radio/pause", waiting.append)
        a.route("**/api/v1/radio/continue", go_on)
        sign_in(a, port)
        assert a.inner_text("#pausebutton") == "Pause"
        assert a.evaluate("document.documentElement.scrollWidth") <= 400  # on a phone, too
        a.click("#pausebutton")
        a.locator("#transmit", has_text="Pausing...").wait_for(timeout=10_000)
        assert a.is_disabled("#pausebutton") and len(waiting) == 1
        now.update(paused=True, paused_by_operator=True)  # the transmission is over
        waiting[0].fulfill(json={"paused_by_operator": True, "transmit": "ok"})
        a.locator("#pausebutton", has_text="Continue").wait_for(timeout=10_000)
        assert a.inner_text("#transmit") == "Paused"
        a.click("#pausebutton")
        a.locator("#transmit", has_text="Transmit ready").wait_for(timeout=10_000)
        assert a.inner_text("#pausebutton") == "Pause" and not errors
        browser.close()


def test_ready_means_the_gateway_the_radio_and_the_modem(demo) -> None:  # type: ignore[no-untyped-def]
    # Decision 0134: "Transmit ready" is not said while one of them is missing.
    port, _ = demo
    now: dict[str, Any] = {"radio": "rigctld", "modem_unavailable": "the sound card is missing"}
    radio: dict[str, Any] = {"kind": "rigctld", "name": "Xiegu G90", "ptt": "cat"}
    radio.update(works_on_hz=14_113_000, dial_hz=14_113_000, mode="CW", works_in="PKTUSB")
    radio.update(paused=True, mode_fits=False, narrow_only=False)
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a = browser.new_page()
        errors: list[str] = []
        a.on("pageerror", lambda e: errors.append(str(e)))
        a.route(
            "**/api/v1/status", lambda route: route.fulfill(json={**route.fetch().json(), **now})
        )
        a.route(
            "**/api/v1/radio", lambda route: route.fulfill(json={**route.fetch().json(), **radio})
        )
        sockets: list[Any] = []
        silent = [False]

        def events(ws: Any) -> None:
            sockets.append(ws)
            hello = json.dumps({"type": "hello", "run": "r", "seq": 0})
            ws.on_message(lambda _: None if silent[0] else ws.send(hello))

        a.route_web_socket("**/api/v1/events", events)
        sign_in(a, port)
        a.locator("#transmit", has_text="Modem unavailable").wait_for(timeout=10_000)
        a.click("#statusbutton")
        a.locator("#status[open]").wait_for(timeout=10_000)
        assert "Transmit\nNot ready: the modem is unavailable" in a.inner_text("#statuslist")
        a.click("#statusclose")

        def event(kind: str) -> None:
            told = {"seq": 1, "type": f"radio.{kind}", "time": None, "data": {}}
            sockets[-1].send(json.dumps(told))

        now.update(modem_unavailable=None, paused=True)
        event("modem_ready")
        a.locator("#transmit", has_text="Paused").wait_for(timeout=10_000)
        a.locator(
            "#bandresult",
            has_text="Paused: the radio is in CW. Set it back to its USB data mode to go on.",
        ).wait_for(timeout=10_000)
        radio.update(mode="AM")
        event("paused")
        a.locator("#bandresult", has_text="the radio is in AM.").wait_for(timeout=10_000)
        now.update(paused=False)
        radio.update(mode="PKTUSB", paused=False, mode_fits=True)
        event("working")
        a.locator("#transmit", has_text="Transmit ready").wait_for(timeout=10_000)
        silent[0] = True
        sockets[-1].close()
        a.locator("#stream", has_text="Reconnecting").wait_for(timeout=10_000)
        assert a.is_hidden("#transmit")
        silent[0] = False
        a.evaluate("state.socket.close()")
        a.locator("#transmit", has_text="Transmit ready").wait_for(timeout=20_000)
        assert not errors
        browser.close()


@pytest.mark.parametrize("role", ["operator", "user"])
def test_a_sound_card_in_another_port_is_offered(demo, role: str) -> None:  # type: ignore[no-untyped-def]
    # Decision 0141: the operator says whether it is the one; anyone else only reads it.
    port, _ = demo
    status: dict[str, Any] = {"radio": "rigctld", "modem_unavailable": "the sound card is missing"}
    status["you"] = {"name": "x", "role": role}
    card = {"id": "usb-1-1.2.1", "name": "Device", "product": "USB Audio Device"}
    radio: dict[str, Any] = {"kind": "rigctld", "name": "Xiegu G90", "ptt": "rts"}
    radio.update(audio="Device", audio_moved=card)
    asked: list[Any] = []
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a = browser.new_page()
        errors: list[str] = []
        a.on("pageerror", lambda e: errors.append(str(e)))
        a.route(
            "**/api/v1/status", lambda route: route.fulfill(json={**route.fetch().json(), **status})
        )
        a.route(
            "**/api/v1/radio", lambda route: route.fulfill(json={**route.fetch().json(), **radio})
        )

        def use(route: Any) -> None:
            asked.append(route.request.post_data_json)
            route.fulfill(json=asked[-1])

        a.route("**/api/v1/radio/use-card", use)
        sockets: list[Any] = []

        def events(ws: Any) -> None:
            sockets.append(ws)
            hello = json.dumps({"type": "hello", "run": "r", "seq": 0})
            ws.on_message(lambda _: ws.send(hello))

        a.route_web_socket("**/api/v1/events", events)
        sign_in(a, port)
        a.click("#statusbutton")
        a.locator("#cardtext", has_text="USB Audio Device, at usb-1-1.2.1.").wait_for(
            timeout=10_000
        )
        assert "Modem\nWaits: its sound card is in another USB port" in a.inner_text("#statuslist")
        assert a.is_visible("#cardbutton") is (role == "operator")
        if role == "operator":
            a.click("#cardbutton")
            a.locator("#statusresult", has_text="uses it from now on").wait_for(timeout=10_000)
            assert asked == [{"id": "usb-1-1.2.1"}] and a.is_hidden("#cardactions")
            radio.update(audio="USB Audio Device", audio_moved=None)
            status.update(modem_unavailable=None)
            ready = {"seq": 1, "type": "radio.modem_ready", "time": None, "data": {}}
            sockets[-1].send(json.dumps(ready))
            a.locator("#statusresult", has_text="The modem is ready.").wait_for(timeout=10_000)
            assert "Modem\nReady" in a.inner_text("#statuslist") and a.is_hidden("#cardactions")
        assert not errors
        browser.close()


@pytest.mark.parametrize("role", ["operator", "user"])
def test_stop_leads_to_recover(demo, role: str) -> None:  # type: ignore[no-untyped-def]
    # Decision 0096: Recover is the operator's, so Status opens for him alone. A stop
    # during the transmit level check leads there too.
    port, _ = demo
    transmit = {"transmit": "ok"}

    def status(route: Any) -> None:
        answer = route.fetch()
        if answer.status != 200:  # nobody is signed in yet
            route.fulfill(response=answer)
            return
        now = {**answer.json(), **transmit, "radio": "rigctld"}
        route.fulfill(json={**now, "you": {**now["you"], "role": role}})

    def radio(route: Any) -> None:
        now = {**route.fetch().json(), **transmit, "kind": "rigctld", "name": "Xiegu G90"}
        route.fulfill(json={**now, "ptt": "cat"})

    def stop(route: Any) -> None:
        transmit["transmit"] = "emergency_stop"
        route.fulfill(json={"transmit": "emergency_stop"})

    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a = browser.new_page()
        errors: list[str] = []
        a.on("pageerror", lambda e: errors.append(str(e)))
        a.route("**/api/v1/status", status)
        a.route("**/api/v1/radio", radio)
        a.route("**/api/v1/radio/stop", stop)
        sign_in(a, port)
        a.locator("#transmit", has_text="Transmit ready").wait_for(timeout=10_000)
        if role == "operator":
            a.route("**/api/v1/levels/check", lambda route: None)  # the burst goes on
            a.evaluate("openCheck()")
            assert a.is_hidden("#checkstop") and a.is_visible("#checkend")
            a.check("#checkload")
            a.click("#checkstart")
            assert a.is_hidden("#checkend")  # Stop is there while the radio transmits
            a.click("#checkstop")
            a.locator("#status[open]").wait_for(timeout=10_000)
            sync_api.expect(a.locator("#recoverbutton")).to_be_in_viewport(ratio=1)
        else:
            a.click("#stopbutton")
        a.locator("#transmit", has_text="Stopped: see Status").wait_for(timeout=10_000)
        assert a.is_hidden("#check")
        assert a.is_visible("#status") == (role == "operator")
        assert not errors
        browser.close()


def test_the_page_says_in_words_why_nothing_may_be_transmitted(demo) -> None:  # type: ignore[no-untyped-def]
    # Decision 0159: the header said "ptt_stuck", and a call was offered to be sent anyway.
    port, _ = demo
    transmit = {"transmit": "ptt_stuck"}

    def status(route: Any) -> None:
        now = {**route.fetch().json(), **transmit, "radio": "rigctld", "channel_busy": True}
        route.fulfill(json=now)

    def radio(route: Any) -> None:
        now = {**route.fetch().json(), **transmit, "kind": "rigctld", "name": "Xiegu G90"}
        route.fulfill(json={**now, "ptt": "rts"})

    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a = browser.new_page()
        errors: list[str] = []
        a.on("pageerror", lambda e: errors.append(str(e)))
        a.route("**/api/v1/status", status)
        a.route("**/api/v1/radio", radio)
        sign_in(a, port)
        a.locator("#transmit", has_text="Transmitting blocked: see Status").wait_for(timeout=10_000)
        a.evaluate(
            "state.sessions = [{id: 9, peer: 'QK1A', state: 'request_sent', responder: false,"
            " call: {try: 1, tries: 5, waits: true}}];"
            " state.peer = 'QK1A'; renderPeerState()"
        )
        assert "Transmitting is stopped: see Status." in a.inner_text("#peerstate")
        assert a.locator("#sendanyway").get_attribute("hidden") is not None
        a.evaluate("state.blocked = false; renderPeerState()")
        assert a.locator("#sendanyway").get_attribute("hidden") is None
        a.click("#statusbutton")
        a.locator("#status[open]").wait_for(timeout=10_000)
        assert "if it is in receive, press Recover" in a.inner_text("#statuslist")
        assert a.is_visible("#recoverbutton")
        transmit["transmit"] = "radio_fault"
        a.evaluate("showStatus()")
        a.locator("#statuslist", has_text="goes on by itself").wait_for(timeout=10_000)
        # The gateway lifts it by itself: the header and the open Status follow the event.
        transmit["transmit"] = "ok"
        a.evaluate(
            "state.socket.onmessage({data: JSON.stringify("
            "{type: 'radio.transmit', seq: state.seq, data: {state: 'ok'}})})"
        )
        a.locator("#transmit", has_text="Transmit ready").wait_for(timeout=10_000)
        a.locator("#statuslist", has_text="goes on by itself").wait_for(
            state="hidden", timeout=10_000
        )
        assert not errors
        browser.close()


def test_tune_is_a_button_beside_the_band(demo) -> None:  # type: ignore[no-untyped-def]
    # Decision 0134, with the answers and events of a gateway on a real radio.
    port, _ = demo
    radio: dict[str, Any] = {"kind": "rigctld", "name": "Xiegu G90", "ptt": "cat"}
    radio.update(works_on_hz=14_113_000, dial_hz=14_113_000, mode="PKTUSB", works_in="PKTUSB")
    radio.update(paused=False, mode_fits=True, narrow_only=False, tuner="none", tune_w=5)
    asked: list[Any] = []
    answers: list[dict[str, Any]] = [
        {"status": 409, "json": {"detail": "channel_busy"}},
        {"status": 202, "json": {"state": "tuning"}},
        {"status": 409, "json": {"detail": "duty_cycle"}},
        {"status": 202, "json": {"state": "tuning"}},
    ]

    def tune(route: Any) -> None:
        asked.append(route.request.post_data_json)
        route.fulfill(**answers[len(asked) - 1])

    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a = browser.new_page(viewport={"width": 400, "height": 800})
        errors: list[str] = []
        a.on("pageerror", lambda e: errors.append(str(e)))
        a.route(
            "**/api/v1/status",
            lambda route: route.fulfill(json={**route.fetch().json(), "radio": "rigctld"}),
        )
        a.route(
            "**/api/v1/radio", lambda route: route.fulfill(json={**route.fetch().json(), **radio})
        )
        a.route("**/api/v1/radio/tune", tune)
        sockets: list[Any] = []

        def events(ws: Any) -> None:
            sockets.append(ws)
            ws.on_message(lambda _: ws.send(json.dumps({"type": "hello", "run": "r", "seq": 0})))

        a.route_web_socket("**/api/v1/events", events)

        def event(kind: str, **data: Any) -> None:
            told = {"seq": 1, "type": f"radio.{kind}", "time": None, "data": data}
            sockets[-1].send(json.dumps(told))

        def says(text: str) -> None:
            a.locator("#bandresult", has_text=text).wait_for(timeout=10_000)

        sign_in(a, port)
        a.locator("#band option:checked", has_text="20 m").wait_for(
            state="attached", timeout=10_000
        )
        assert a.is_hidden("#tunebutton")  # no tuner that Pyrsos can start
        radio.update(tuner="builtin", paused=True, dial_hz=7_000_000)
        event("paused")
        a.locator("#tunebutton:disabled").wait_for(timeout=10_000)  # a tune would set the dial
        radio.update(paused=False, dial_hz=14_113_000)
        event("working")
        a.locator("#tunebutton:enabled").wait_for(timeout=10_000)
        assert "5 W" in str(a.get_attribute("#tunebutton", "title"))
        a.click("#tunebutton")
        says("The channel is busy.")
        assert a.inner_text("#tunebutton") == "Tune anyway"
        a.click("#tunebutton")
        says("Waiting to tune")
        event("tune_started", frequency_hz=14_113_000)
        says("Tuning, with about 5 W")
        assert a.is_disabled("#tunebutton") and a.is_disabled("#band")
        event("tune_completed", frequency_hz=14_113_000, seconds=2.6)
        event("working")
        says("Tuned in 2.6 s.")
        assert a.inner_text("#tunebutton") == "Tune" and a.is_enabled("#tunebutton")
        a.click("#tunebutton")
        says("Wait a minute, then tune.")
        event("tune_failed", frequency_hz=14_113_000, reason="tune_overrun")
        says("The tune failed: tune_overrun.")
        place = {"frequency_hz": 14_113_000}
        assert asked == [
            {**place, "anyway": False},
            {**place, "anyway": True},
            {**place, "anyway": False},
        ]
        # Another band: no tune until the page knows where the station works then.
        chosen: list[Any] = []
        looked: list[Any] = []
        a.route("**/api/v1/radio/use-frequency", chosen.append)
        a.route("**/api/v1/radio", looked.append)
        with a.expect_request("**/api/v1/radio/use-frequency"):
            a.select_option("#band", "40 m")
        assert a.is_disabled("#tunebutton") and a.is_disabled("#band")
        with a.expect_request("**/api/v1/radio"):
            chosen[0].fulfill(json={"works_on_hz": 7_116_000, "mode": "PKTUSB", "mode_fits": True})
        assert a.is_disabled("#tunebutton")
        radio.update(works_on_hz=7_116_000, dial_hz=7_116_000)
        looked[0].fulfill(json={**looked[0].fetch().json(), **radio})
        a.locator("#tunebutton:enabled").wait_for(timeout=10_000)
        a.click("#tunebutton")
        says("Waiting to tune")
        assert asked[-1] == {"frequency_hz": 7_116_000, "anyway": False}
        assert a.evaluate("document.documentElement.scrollWidth") <= 400
        assert not errors
        browser.close()


def test_the_operator_sends_a_call_anyway(demo) -> None:  # type: ignore[no-untyped-def]
    # Decisions 0130 and 0159: offered for as long as a call waits, whether or not
    # something is heard at that second.
    port, _ = demo
    channel: dict[str, Any] = {"channel_busy": False, "transmitting": False}
    waits: dict[str, Any] = {"waits": False, "try": 1}  # whatever try the demo is at

    def sessions(route: Any) -> None:
        if route.request.method != "GET":
            route.continue_()
            return
        shown = route.fetch().json()
        for one in shown:
            if one.get("call"):
                one["call"].update(waits)
        route.fulfill(json=shown)

    posted: list[str] = []

    def anyway(route: Any) -> None:
        posted.append(route.request.url)
        route.fulfill(status=202, json={"id": 1, "state": "sending"})

    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a = browser.new_page()
        errors: list[str] = []
        a.on("pageerror", lambda e: errors.append(str(e)))
        a.route(
            "**/api/v1/status",
            lambda route: route.fulfill(json={**route.fetch().json(), **channel}),
        )
        a.route("**/api/v1/sessions", sessions)
        a.route("**/api/v1/sessions/*/send-anyway", anyway)
        sign_in(a, port)
        a.fill("#connectform input", "QK1A")
        a.click("#connectform button")
        a.locator("#peerstate", has_text="Calling").wait_for(timeout=10_000)
        assert a.is_hidden("#sendanyway")
        channel["transmitting"] = True
        a.locator("#peerstate", has_text="Transmitting").wait_for(timeout=10_000)
        assert a.is_hidden("#sendanyway")
        channel["transmitting"], waits["waits"] = False, True
        a.locator("#sendanyway").wait_for(timeout=10_000)
        assert "Listening before the call, try 1 of 5." in a.inner_text("#peerstate")
        channel["channel_busy"] = True
        a.locator("#peerstate", has_text="The channel is busy: try 1 of 5 waits.").wait_for()
        assert a.is_visible("#sendanyway")
        for change, says in (
            ({"modem_unavailable": "no card"}, "The modem is unavailable: see Status."),
            ({"modem_unavailable": None, "paused": True}, "The station is paused."),
        ):
            channel.update(change)
            a.locator("#peerstate", has_text=says).wait_for(timeout=10_000)
            assert a.is_hidden("#sendanyway")
        channel["paused"] = False
        a.locator("#sendanyway").click()
        a.locator("#sendanyway").wait_for(state="hidden", timeout=10_000)
        a.wait_for_timeout(2_500)  # the page asks again meanwhile, once a second
        a.locator("#peerstate", has_text="The call goes out in a moment.").wait_for()
        assert a.is_hidden("#sendanyway") and len(posted) == 1  # once for each try
        waits["try"] = 2
        a.locator("#sendanyway").wait_for(timeout=10_000)  # the next one waits as well
        channel["channel_busy"], waits["waits"] = False, False
        # Decision 0140: how long until the next try, second by second.
        a.locator(
            "#peerstate", has_text=re.compile(r"Listening for an answer\. Next try in \d")
        ).wait_for(timeout=20_000)
        assert not errors
        browser.close()


def test_the_page_ends_a_station_that_an_icon_started(demo) -> None:  # type: ignore[no-untyped-def]
    port, _ = demo
    asked: list[str] = []

    def end(route: Any) -> None:
        asked.append(route.request.method)
        route.fulfill(status=202, json={"state": "ending"})

    with sync_api.sync_playwright() as p:
        browser = launch(p)
        page = browser.new_page()
        sign_in(page, port)
        page.click("#statusbutton")
        page.locator("#status[open]").wait_for(timeout=10_000)
        assert page.is_hidden("#endpyrsos")  # this demo has a terminal
        page.route(
            "**/api/v1/status",
            lambda route: route.fulfill(json={**route.fetch().json(), "can_end": True}),
        )
        page.route("**/api/v1/end", end)
        page.click("#statusclose")
        page.click("#statusbutton")
        page.click("#endpyrsos")
        page.locator("#ended").wait_for(timeout=10_000)
        page.wait_for_timeout(1_500)  # it does not try to come back
        assert page.is_visible("#ended") and page.is_hidden("#app") and page.is_hidden("#stream")
        assert asked == ["POST"]
        browser.close()


def test_the_page_says_how_this_pyrsos_is_updated(demo) -> None:  # type: ignore[no-untyped-def]
    # A line for the terminal, or the new installer where one put it there (decision 0162).
    port, _ = demo
    newer = {
        "daily": True,
        "answered": True,
        "newer": True,
        "latest": "9.0.0",
        "notes": "https://example.org/9.0.0",
        "update": "a line",
    }
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        page = browser.new_page()
        page.route("**/api/v1/newer", lambda route: route.fulfill(json=newer))
        for line in ("a line", None):
            newer["update"] = line
            sign_in(page, port)
            page.click("#newerpill")
            page.locator("#newernotes").wait_for(timeout=10_000)
            assert page.is_visible("#newerline") is (line is not None)
            assert page.is_visible("#newerinstaller") is (line is None)
            page.click("#statusclose")
        browser.close()


def test_the_operator_moves_a_session_and_is_told_what_happened(demo) -> None:  # type: ignore[no-untyped-def]
    # Decision 0133, with the answers and events of a gateway on a real radio.
    port, _ = demo
    asked: list[Any] = []
    session = {"id": 7, "peer": "QD1ABC", "state": "connected", "responder": False}

    def move(route: Any) -> None:
        asked.append(route.request.post_data_json)
        route.fulfill(status=202, json={"id": 7, "state": "moving"})

    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a = browser.new_page(viewport={"width": 400, "height": 800})
        errors: list[str] = []
        a.on("pageerror", lambda e: errors.append(str(e)))
        a.route("**/api/v1/sessions", lambda r: r.fulfill(json=[{**session, "can_move": True}]))
        a.route("**/api/v1/sessions/7/move", move)
        sockets: list[Any] = []

        def events(ws: Any) -> None:
            sockets.append(ws)
            ws.on_message(lambda _: ws.send(json.dumps({"type": "hello", "run": "r", "seq": 0})))

        a.route_web_socket("**/api/v1/events", events)
        sign_in(a, port)

        def event(kind: str) -> None:
            data = {"id": 7, "peer": "QD1ABC"}
            told = {"seq": 1, "type": f"session.{kind}", "time": None, "data": data}
            sockets[-1].send(json.dumps(told))

        def says(text: str) -> None:
            a.locator("#movestate", has_text=text).wait_for(timeout=10_000)

        a.evaluate("openPeer('QD1ABC')")
        assert a.is_hidden("#moveform") and a.is_hidden("#movestate")
        assert a.inner_text("#movebutton") == "QSY"
        a.click("#movebutton")
        a.fill("#movekhz", "14116.5")
        a.click("#moveform button[type=submit]")
        says("Asking QD1ABC to QSY to 14116.5 kHz")
        assert asked == [{"frequencies_hz": [14_116_500]}]
        assert a.is_hidden("#movebutton") and a.is_hidden("#moveform")
        event("qsy_rendezvous_failed")
        says("The QSY to 14116.5 kHz didn't work. Going back")
        assert a.is_hidden("#movebutton")
        event("link_lost")
        event("resumed")
        says("didn't work. You are both back.")
        a.click("#movestate button")  # Try again
        says("Asking QD1ABC")
        assert len(asked) == 2 and asked[0] == asked[1]
        event("qsy_moved")
        says("You are both on 14116.5 kHz now.")
        a.locator("#movebutton").wait_for(timeout=10_000)
        assert a.locator("#movestate button").count() == 0
        assert a.evaluate("document.documentElement.scrollWidth") <= 400
        event("qsy_rejected")
        says("QD1ABC does not go to 14116.5 kHz")
        # The same from the bar of an open app: the session is the station's.
        a.click("#appstab")
        a.click("#applist li button")
        a.click("#applink")
        a.fill("#appmovekhz", "14117")
        a.click("#appmoveform button")
        a.locator("#applinktext", has_text="Asking QD1ABC to QSY to 14117.0 kHz").wait_for(
            timeout=10_000
        )
        assert asked[2] == {"frequencies_hz": [14_117_000]} and a.is_hidden("#applinks")
        a.click("#applink")
        assert a.is_hidden("#appmoveform")  # one at a time
        event("qsy_rejected")
        a.click("#applinktext button")  # Try again
        a.locator("#applinktext", has_text="Asking QD1ABC").wait_for(timeout=10_000)
        assert asked[3] == asked[2]
        event("qsy_moved")
        a.locator("#applinktext", has_text="You are both on 14117.0 kHz now.").wait_for(
            timeout=10_000
        )
        a.click("#applink")
        a.locator("#appmoveform").wait_for(timeout=10_000)
        assert a.evaluate("document.documentElement.scrollWidth") <= 400
        assert not errors
        browser.close()


def test_the_operator_is_asked_about_a_qsy(demo) -> None:  # type: ignore[no-untyped-def]
    # Decision 0170, with the answers and events of a gateway on a real radio.
    port, _ = demo
    session = {"id": 7, "peer": "QD1ABC", "state": "connected", "responder": True}
    view: dict[str, Any] = {**session, "can_move": False, "asked_hz": [7_116_000]}
    radio: dict[str, Any] = {"kind": "rigctld", "name": "Xiegu G90", "ptt": "cat"}
    radio.update(works_on_hz=14_113_000, dial_hz=14_113_000, mode="PKTUSB", works_in="PKTUSB")
    radio.update(paused=False, mode_fits=True, narrow_only=False, tuner="builtin", tune_w=5)
    radio.update(session_hz=None)
    moves = {"available": True, "by_itself": False}
    other = {"callsign": "QK1A", "presence": "recent", "heard_age_s": 40, "two_way_age_s": None}
    said: list[Any] = []

    def answer(route: Any) -> None:
        said.append(route.request.post_data_json)
        view["asked_hz"] = []
        route.fulfill(status=202, json={"id": 7, **said[-1]})

    def choose(route: Any) -> None:
        if route.request.method == "POST":
            moves.update(route.request.post_data_json)
        route.fulfill(json=moves)

    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a = browser.new_page(viewport={"width": 400, "height": 800})
        errors: list[str] = []
        a.on("pageerror", lambda e: errors.append(str(e)))
        a.route(
            "**/api/v1/status",
            lambda route: route.fulfill(json={**route.fetch().json(), "radio": "rigctld"}),
        )
        a.route(
            "**/api/v1/radio", lambda route: route.fulfill(json={**route.fetch().json(), **radio})
        )
        a.route("**/api/v1/sessions", lambda route: route.fulfill(json=[view]))
        a.route("**/api/v1/sessions/7/move-answer", answer)
        a.route("**/api/v1/moves", choose)
        a.route("**/api/v1/stations", lambda route: route.fulfill(json=[{**other, "link": None}]))
        sockets: list[Any] = []

        def events(ws: Any) -> None:
            sockets.append(ws)
            ws.on_message(lambda _: ws.send(json.dumps({"type": "hello", "run": "r", "seq": 0})))

        a.route_web_socket("**/api/v1/events", events)

        def event(kind: str) -> None:
            data = {"id": 7, "peer": "QD1ABC"}
            told = {"seq": 1, "type": f"session.{kind}", "time": None, "data": data}
            sockets[-1].send(json.dumps(told))

        sign_in(a, port)
        question = a.locator("#calls li", has_text="QD1ABC asks for QSY to 7116.0 kHz")
        question.wait_for(timeout=10_000)
        assert a.title() == "QD1ABC asks for a QSY"
        a.locator("#band option:checked", has_text="20 m").wait_for(
            state="attached", timeout=10_000
        )
        a.click("#appstab")  # it is asked whatever is looked at
        assert question.is_visible()
        assert a.evaluate("document.documentElement.scrollWidth") <= 400
        question.get_by_role("button", name="Go").click()
        a.locator("#calls").wait_for(state="hidden", timeout=10_000)
        assert said == [{"frequency_hz": 7_116_000}]
        a.click("#imtab")
        a.evaluate("openPeer('QD1ABC')")
        state = a.locator("#movestate")
        state.get_by_text("Going to 7116.0 kHz with QD1ABC").wait_for(timeout=10_000)
        event("qsy_moved")  # another band: the antenna may have to be tuned
        state.get_by_text("You are both on 7116.0 kHz now. Press Tune if").wait_for(timeout=10_000)
        view["asked_hz"] = [7_116_000]
        event("qsy_asked")
        question.get_by_role("button", name="Stay").click()
        a.locator("#calls").wait_for(state="hidden", timeout=10_000)
        assert said[1:] == [{"frequency_hz": None}]
        event("qsy_unanswered")
        state.get_by_text("asked for a QSY and got no answer").wait_for(timeout=10_000)
        # The station's own switch, off until the operator turns it on.
        a.click("#statusbutton")
        a.click("#statusadvanced summary")
        a.locator("#moving").wait_for(timeout=10_000)
        assert not a.is_checked("#movesbyitself")
        a.click("#moving")
        a.locator("#movesbyitself:checked").wait_for(state="attached", timeout=10_000)
        assert moves["by_itself"] is True
        a.click("#statusclose")
        # Who opened the session is told that the frequency is another's too.
        view.update(can_move=True, responder=False)
        event("closed")
        state.get_by_text("QK1A is on this frequency too. QSY leaves it free.").wait_for(
            timeout=10_000
        )
        assert a.is_visible("#movebutton")
        assert not errors
        browser.close()


def test_a_band_is_the_one_choice_before_the_first_call(demo) -> None:  # type: ignore[no-untyped-def]
    # Decision 0132, with the answers of a gateway on a real radio in place of the demo's.
    # The page is the gateway's, and Pyrsos-IM an area of its own on it; nothing about
    # levels is asked, and the sliders are under Settings in the gateway's Status.
    port, _ = demo
    radio: dict[str, Any] = {
        "kind": "rigctld",
        "name": "Xiegu G90",
        "ptt": "cat",
        "dial_hz": 7_000_000,
        "works_on_hz": None,
        "paused": True,
        "mode": "CW",
        "works_in": None,
        "mode_fits": False,
        "narrow_only": False,
    }
    levels: dict[str, Any] = {
        "open": True,
        "transmit": 30,
        "transmit_checked": False,
        "receive": 60,
        "receive_state": "good",
        "heard": {"peak_dbfs": -18.0, "rms_dbfs": -41.0, "advice": "good"},
    }
    posted: list[Any] = []
    checks: list[Any] = []
    answers = [
        {"state": "asking", "first": True, "sent": True, "level": 30},
        {"state": "asking", "first": False, "sent": False, "level": 40},
        {"state": "asking", "first": False, "sent": True, "level": 40},
        {"state": "done", "first": False, "sent": None, "level": 30, "power_w": 7.5},
    ]

    def status(route: Any) -> None:
        now = {"radio": "rigctld", "paused": radio["paused"]}
        route.fulfill(json={**route.fetch().json(), **now})

    def use(route: Any) -> None:
        posted.append(route.request.post_data_json)
        hz = posted[-1]["frequency_hz"]
        if hz == 1_846_000:
            route.fulfill(status=409, json={"detail": "frequency_refused"})
            return
        radio.update(dial_hz=hz, works_on_hz=hz, paused=False, mode="PKTUSB", mode_fits=True)
        route.fulfill(json={"works_on_hz": hz, "mode": "PKTUSB", "mode_fits": True})

    def level(route: Any) -> None:
        if route.request.method == "POST":
            posted.append(route.request.post_data_json)
            levels.update(receive=70, receive_state="operator")
        route.fulfill(json=levels)

    def check(route: Any) -> None:
        checks.append(route.request.post_data_json.get("answer"))
        if len(checks) == 4:
            levels["transmit_checked"] = True
        route.fulfill(json=answers[len(checks) - 1])

    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a = browser.new_page(viewport={"width": 400, "height": 800})
        errors: list[str] = []
        a.on("pageerror", lambda e: errors.append(str(e)))
        a.route("**/api/v1/status", status)
        a.route(
            "**/api/v1/radio",
            lambda route: route.fulfill(json={**route.fetch().json(), **radio}),
        )
        a.route("**/api/v1/radio/use-frequency", use)
        a.route("**/api/v1/levels", level)
        a.route("**/api/v1/levels/check", check)
        sign_in(a, port)
        a.locator("#band option", has_text="20 m, 14113.0 kHz").wait_for(
            state="attached", timeout=10_000
        )
        assert a.inner_text("#brandname") == "Pyrsos gateway"
        assert a.inner_text("#areas") == "Pyrsos-IM\nApps" and a.is_hidden("#imname")
        # The band is the station's: it stays when an app is looked at.
        a.click("#appstab")
        assert a.is_visible("#band") and a.is_hidden("#app")
        a.click("#imtab")
        assert a.inner_text("#band option:checked") == "Choose a band"
        assert a.is_visible("#stepband")
        for control in a.locator("input[type=range]").all():
            assert not control.is_visible()
        a.select_option("#band", "160 m")
        a.locator("#bandresult", has_text="did not go to that frequency").wait_for(timeout=10_000)
        a.select_option("#band", "20 m")
        a.locator("#transmit", has_text="Transmit ready").wait_for(timeout=10_000)
        a.locator("#stepband").wait_for(state="hidden", timeout=10_000)
        assert a.input_value("#band") == "20 m"
        assert posted[-1] == {
            "frequency_hz": 14_113_000,
            "narrow_only": False,
            "end_sessions": False,
        }

        # The station's own beacons, which the demo has on (decision 0148).
        a.locator("#beacontext", has_text="beacon").wait_for(timeout=10_000)
        assert a.is_checked("#beacons")
        a.uncheck("#beacons")
        a.locator("#beacontext", has_text="The radio sends a short beacon by itself").wait_for(
            timeout=10_000
        )
        a.check("#beacons")
        a.locator("#beacontext", has_text=re.compile("^(Last|Next|A) beacon")).wait_for(
            timeout=10_000
        )

        a.click("#statusbutton")
        a.locator("#status[open]").wait_for(timeout=10_000)
        assert "Transmit level\nLow, not checked yet" in a.inner_text("#statuslist")
        assert "Receive level\nSet" in a.inner_text("#statuslist")
        assert not a.is_visible("#transmitlevel")  # Settings is closed
        a.click("#statusadvanced summary")
        # Where the station is, which the beacons say (decision 0171).
        assert a.inner_text("#stationcall") == "DEMO1"
        place = a.locator("#locator")
        sync_api.expect(place).to_have_value("KN10")  # the demo's
        place.fill("nowhere")
        place.press("Enter")
        a.locator("#stationerror", has_text="This is not a locator").wait_for(timeout=10_000)
        place.fill("kn10ab")
        place.blur()
        sync_api.expect(place).to_have_value("KN10AB")
        assert a.inner_text("#stationerror") == ""
        # From the browser's position, as exactly as the browser knows it.
        origin = f"http://127.0.0.1:{port}"
        a.context.grant_permissions(["geolocation"], origin=origin)
        for metres, locator, says in (
            (40, "KN10LP", "Found to within 1 km"),
            (20_000, "KN10", "Found to within 20 km"),
        ):
            here = {"latitude": 40.64, "longitude": 22.94, "accuracy": metres}
            a.context.set_geolocation(here)
            a.click("#findplace")
            a.locator("#placetext", has_text=says).wait_for(timeout=10_000)
            sync_api.expect(place).to_have_value(locator)
        a.context.set_geolocation({**here, "accuracy": 300_000})
        a.click("#findplace")
        a.locator("#placetext", has_text="not accurate enough").wait_for(timeout=10_000)
        sync_api.expect(place).to_have_value("KN10")
        a.context.clear_permissions()
        a.click("#findplace")
        a.locator("#placetext", has_text="Type your locator").wait_for(timeout=10_000)
        for lat, lon, whole in ((41.714775, -72.727260, "FN31pr"), (-33.86, 151.21, "QF56od")):
            assert a.evaluate(f"locatorOf({lat}, {lon}, 6)") == whole.upper()
        assert a.evaluate("locatorOf(90, 180, 6)") == "RR99XX"
        place.fill("KN10")
        place.press("Enter")

        # Close stays in sight at the end of a long window.
        before = a.viewport_size
        a.set_viewport_size({**before, "height": 420})
        end = "(d) => { d.scrollTop = d.scrollHeight; return d.scrollTop; }"
        assert a.locator("#status").evaluate(end) > 100
        sync_api.expect(a.locator("#statusclose")).to_be_in_viewport(ratio=1)
        above = "(h) => h.getBoundingClientRect().top - h.parentElement.getBoundingClientRect().top"
        assert a.locator("#status header").evaluate(above) < 2  # and nothing shows over it
        a.set_viewport_size(before)

        a.click("#levelstab")
        a.fill("#receive", "70")
        a.locator("#receiveauto:not(:checked)").wait_for(timeout=10_000)
        assert posted[-1] == {"receive": 70}
        a.click("#devicestab")  # one thing at a time
        assert a.is_visible("#deviceform") and a.is_hidden("#receive")
        a.click("#levelstab")
        assert a.is_hidden("#deviceform") and a.is_visible("#receive")

        # The check: one question after each burst, and no percentage.
        a.click("#checkbutton")
        assert a.is_disabled("#checkstart")  # until an antenna or a dummy load is stated
        a.check("#checkload")
        a.click("#checkstart")
        a.locator("#checktext", has_text="What was the highest power?").wait_for(timeout=10_000)
        assert a.is_hidden("#checkstop") and a.is_visible("#checkend")
        a.click("#powerok")  # without a number nothing happens
        a.fill("#power", "4.5")
        a.click("#powerok")
        a.locator("#checktext", has_text="broke off").wait_for(timeout=10_000)
        assert a.is_hidden("#powerrow")
        a.click("#checkstart")
        a.locator("#checktext", has_text="What was the highest power?").wait_for(timeout=10_000)
        assert a.input_value("#power") == ""
        a.click("#powernone")
        done = "{level: 100, power_w: 2, loudest: %s}"
        assert "raise the level of its data input" in a.evaluate(f"checkDone({done % 'true'})")
        assert "data input" not in a.evaluate(f"checkDone({done % 'false'})")
        a.locator("#checktext", has_text="Done: 30 %, about 7.5 W. If you change").wait_for(
            timeout=10_000
        )
        assert checks == [None, 4.5, "again", 0]
        assert a.evaluate("document.documentElement.scrollWidth") <= 400
        a.click("#checkend")
        assert a.is_hidden("#check")
        a.click("#statusbutton")
        a.locator("#statuslist", has_text="Set for this station").wait_for(timeout=10_000)
        assert not errors
        browser.close()


def test_a_browser_that_cannot_launch_skips_unless_one_is_required(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PYRSOS_REQUIRE_BROWSER", raising=False)
    with pytest.raises(pytest.skip.Exception, match="Executable doesn't exist at /x$"):
        launch(NoBrowser)
    monkeypatch.setenv("PYRSOS_REQUIRE_BROWSER", "1")
    with pytest.raises(sync_api.Error):
        launch(NoBrowser)


def test_the_operator_answers_a_call(demo) -> None:  # type: ignore[no-untyped-def]
    # Decision 0139. DEMO1 calls; the operator of DEMO2 accepts, then declines.
    port, _ = demo
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a, b = browser.new_page(), browser.new_page(viewport={"width": 400, "height": 800})
        errors: list[str] = []
        b.on("pageerror", lambda e: errors.append(str(e)))
        sign_in(a, port)
        sign_in(b, port + 1)
        assert b.is_checked("#automatic") and not b.is_checked("#ring")  # the demo's own choice
        with b.expect_response("**/api/v1/calls"):
            b.uncheck("#automatic")
        with b.expect_response("**/api/v1/calls"):
            b.check("#ring")
        b.locator("#automatic:not(:checked)").wait_for(timeout=10_000)

        def call() -> None:
            a.fill("#connectpeer", "demo2")
            a.click("#connectform button")
            b.locator("#calls li", has_text="DEMO1 is calling").wait_for(timeout=60_000)

        call()
        assert b.title() == "DEMO1 is calling"
        assert b.evaluate("document.documentElement.scrollWidth") <= 400
        b.click("#calls button:text('Accept')")
        b.locator("#peerstate", has_text="Connected").wait_for(timeout=60_000)
        assert b.inner_text("#peer") == "DEMO1" and b.is_hidden("#calls")
        assert b.title() == "Pyrsos gateway · DEMO2" and b.is_hidden("#missedpanel")
        a.locator("#stations li", has_text="DEMO2").locator("button", has_text="Close").click()
        a.locator("#stations li", has_text="DEMO2").locator("button", has_text="Connect").wait_for(
            timeout=60_000
        )
        b.locator("#stations li", has_text="DEMO1").locator("button", has_text="Connect").wait_for(
            timeout=60_000
        )
        call()
        b.click("#calls button:text('Decline')")
        b.locator("#calls").wait_for(state="hidden", timeout=30_000)
        a.locator("#peerstate", has_text="The call was declined, or nobody answered.").wait_for(
            timeout=30_000
        )
        assert b.is_hidden("#missedpanel") and not errors
        browser.close()


def test_missed_calls_are_listed_until_dismissed(demo) -> None:  # type: ignore[no-untyped-def]
    port, _ = demo
    missed = [
        {"peer": "SV1TEU/P", "time": 1_800_000_000, "calls": 2},
        {"peer": "QD1ABC", "time": None, "calls": 1},
    ]

    def dismiss(route: Any) -> None:
        assert route.request.url.endswith("/calls/missed/SV1TEU/P")
        del missed[0]
        route.fulfill(status=204)

    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a = browser.new_page()
        a.route(
            "**/api/v1/calls",
            lambda r: r.fulfill(json={"automatic": False, "ring": False, "missed": missed}),
        )
        a.route("**/api/v1/calls/missed/**", dismiss)
        sign_in(a, port)
        row = a.locator("#missed li", has_text="SV1TEU/P")
        row.wait_for(timeout=10_000)
        assert "2 calls, last 2027-01-15 08:00 UTC" in row.inner_text()
        row.get_by_label("Take SV1TEU/P off the list").click()
        row.wait_for(state="detached", timeout=10_000)
        assert a.locator("#missed li").count() == 1
        browser.close()


def test_the_help_opens_where_the_operator_is(demo) -> None:  # type: ignore[no-untyped-def]
    """Its topics are a menu beside the text; a phone shows the menu, then a topic (0174)."""
    port, _ = demo
    errors: list[str] = []
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        page = browser.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        sign_in(page, port)
        shown, menu = page.locator("#helptopics h3:visible"), page.locator("#helpmenu")
        page.click("#helpbutton")
        assert shown.all_inner_texts() == ["Start here"]
        # The demo has no radio, so nothing of a band is offered.
        assert menu.get_by_role("button", name="Band and tuning").count() == 0
        for name in menu.locator("button:visible").all_inner_texts():
            menu.get_by_role("button", name=name, exact=True).click()
            assert shown.all_inner_texts() == [name]
            assert menu.locator("[aria-current=true]").all_inner_texts() == [name]
        page.keyboard.press("Escape")

        page.click("#appstab")
        page.click("#helpbutton")
        assert shown.all_inner_texts() == ["Apps"] and page.locator("#helpback").is_hidden()
        page.click("#helpclose")

        def with_a_radio(route: Any) -> None:
            answer = route.fetch()
            route.fulfill(json={**answer.json(), "radio": "rigctld"})

        page.route("**/api/v1/status", with_a_radio)
        page.set_viewport_size({"width": 390, "height": 780})
        page.reload()
        page.locator("#bandbar").wait_for(timeout=10_000)
        page.click("#helpbutton")
        assert menu.is_visible() and shown.count() == 0
        menu.get_by_role("button", name="Band and tuning").click()
        assert shown.all_inner_texts() == ["Band and tuning"] and menu.is_hidden()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.click("#helpback")
        assert menu.is_visible() and shown.count() == 0
        browser.close()
    assert errors == []


def test_the_operator_adds_a_prefix_and_a_suffix(demo) -> None:  # type: ignore[no-untyped-def]
    """Decision 0175, with the answers of a gateway on a real radio in place of the demo's."""
    port, _ = demo
    own = {"callsign": "SV1TEU", "prefix": "", "home": "SV1TEU", "suffix": ""}
    asked: list[Any] = []
    answers = [(409, {"detail": "session_open"}), (202, None)]

    def callsign(route: Any) -> None:
        if route.request.method == "GET":
            route.fulfill(json=own)
            return
        asked.append(route.request.post_data_json)
        status, body = answers.pop(0)
        route.fulfill(status=status, json=body)

    def status(route: Any) -> None:
        route.fulfill(json={**route.fetch().json(), "callsign": "SV1TEU"})

    with sync_api.sync_playwright() as p:
        browser = launch(p)
        page = browser.new_page(viewport={"width": 390, "height": 800})
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/api/v1/callsign", callsign)
        page.route("**/api/v1/status", status)
        sign_in(page, port)
        page.click("#statusbutton")
        page.locator("#statusadvanced summary").click()
        page.locator("#callprefix").wait_for(timeout=10_000)
        assert (
            page.inner_text("#stationcall") == "SV1TEU" and page.locator("#callbutton").is_hidden()
        )
        page.fill("#callprefix", "dl/")
        page.fill("#callsuffix", "p")
        assert "On the air: DL/SV1TEU/P." in page.inner_text("#calltext")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.click("#callbutton")
        page.locator("#calltext", has_text="A session is open.").wait_for(timeout=10_000)
        page.click("#callbutton")
        page.locator("#calltext", has_text="starts again as DL/SV1TEU/P").wait_for(timeout=10_000)
        assert asked == [{"prefix": "dl/", "suffix": "p"}] * 2
        browser.close()
    assert errors == []


def test_the_page_in_spanish_fits_a_phone(demo) -> None:  # type: ignore[no-untyped-def]
    """Its texts are longer: no button and no field stands outside the settings it is in."""
    port, _ = demo
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        context = browser.new_context(locale="es", viewport={"width": 390, "height": 800})
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        sign_in(page, port)
        assert page.input_value("#language") == "es"
        sync_api.expect(page.locator("#appstab")).to_have_text("Aplicaciones")
        page.click("#statusbutton")
        page.locator("#statusadvanced summary").click()
        page.click("#mapstab")
        sync_api.expect(page.locator("#statusadvanced")).to_contain_text("Hacia cada lado")
        outside = page.evaluate("""() => {
          const box = document.getElementById("statusadvanced"), edge = box.getBoundingClientRect();
          return [...box.querySelectorAll("button, input, select")]
            .filter((e) => e.offsetParent && e.getBoundingClientRect().right > edge.right)
            .map((e) => e.id || e.textContent);
        }""")
        assert outside == []
        browser.close()
    assert errors == []


def test_the_daily_look_is_shown_as_it_is_now(demo) -> None:  # type: ignore[no-untyped-def]
    """Another device changed it meanwhile; and the page asks each hour, in Apps too."""
    port, _ = demo
    now = {"daily": False, "answered": True, "newer": None, "latest": None, "notes": None}
    asked: list[str] = []

    def newer(route: Any) -> None:
        asked.append(route.request.method)
        route.fulfill(json={**now, "update": None})

    with sync_api.sync_playwright() as p:
        browser = launch(p)
        page = browser.new_page()
        page.clock.install()
        page.route("**/api/v1/newer", newer)
        sign_in(page, port)
        page.click("#statusbutton")
        page.locator("#newer").wait_for(timeout=10_000)
        assert not page.locator("#newerdaily").is_checked()
        page.click("#statusclose")
        now["daily"] = True
        page.click("#statusbutton")
        sync_api.expect(page.locator("#newerdaily")).to_be_checked(timeout=10_000)
        page.click("#statusclose")
        page.click("#appstab")
        before = len(asked)
        with page.expect_response("**/api/v1/newer", timeout=20_000):
            page.clock.fast_forward("01:01:00")
        assert len(asked) > before
        browser.close()
