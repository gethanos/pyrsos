# SPDX-License-Identifier: AGPL-3.0-or-later
"""Apps on the page, in a real browser against the running demo (decision 0168): an app that
sends and receives, and one that tries to get out of its box."""

import base64
import json
import random
import re
import socket
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from tests.e2e.test_ui_browser import demo, launch, sign_in, sync_api
from tests.unit.gateway.test_apps_guide import smallest_app
from tests.unit.gateway.test_maps import world

__all__ = ["demo"]  # the fixture

BLOCK = {
    "name": "Notes",
    "release": "1.0",
    "author": "QK1A",
    "licence": "AGPL-3.0-or-later",
    "profile": "0x9A41",
    "version": 1,
    "identity": "5f3c0a9be1d27488",
}
APPS = Path(__file__).parent / "apps"
NOTES = (APPS / "notes.js").read_text(encoding="utf-8")


def escape(net: int, stun: str) -> str:
    script = (APPS / "escape.js").read_text(encoding="utf-8")
    return script.replace("NET", str(net)).replace("STUN", stun)


def own_address() -> str:
    """Of this computer in its network: a browser does no WebRTC over the loopback alone."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))  # sends nothing
        return str(s.getsockname()[0])


def app_file(script: str, **changes: Any) -> dict[str, Any]:
    block = json.dumps({**BLOCK, **changes})
    text = (
        "<!doctype html><meta charset=utf-8><title>x</title>"
        f'<script type="application/json" id="pyrsos-app">{block}</script>'
        f"<body><p>app</p><script>{script}</script>"
    )
    return {"name": "app.html", "mimeType": "text/html", "buffer": text.encode()}


def add_app(page: Any, file: dict[str, Any]) -> None:
    page.click("#appstab")
    page.set_input_files("#appfile", file)


@pytest.mark.timeout(300)
def test_two_stations_use_an_app(demo: Any) -> None:
    port, _ = demo
    errors: list[str] = []
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a, b = browser.new_page(), browser.new_page()
        for page, at in ((a, port), (b, port + 1)):
            page.on("pageerror", lambda e: errors.append(str(e)))
            sign_in(page, at)
            assert page.is_visible("#app") and page.is_hidden("#apps")
            page.click("#appstab")
            assert page.is_hidden("#app")
            page.click("#applist button:has-text('Remove')")  # the demo's example
            page.click("#appyes")
            page.locator("#applist li", has_text="Weather").wait_for(state="detached")
            ours = page.locator("#applist li", has_text="Station map")  # comes with the gateway
            assert "Comes with Pyrsos" in ours.inner_text()
            assert page.locator("#applist button:has-text('Remove')").count() == 0
        add_app(a, {"name": "x.html", "mimeType": "text/html", "buffer": b"<p>no app"})
        a.locator("#apperror", has_text="This file is not an app").wait_for(timeout=10_000)
        for page in (a, b):
            add_app(page, app_file(NOTES))
            page.locator("#applist li", has_text="Notes").wait_for(timeout=10_000)
            assert page.inner_text("#apperror") == ""
            notes = page.locator("#applist li", has_text="Notes")
            assert not notes.locator("input").is_checked()  # a new one is off
            assert (
                notes.locator("label").inner_text() == "Off"
                and "experimental" in notes.inner_text()
            )
        a.click("#applist li:has-text('Notes') button:has-text('Open')")
        app = a.frame_locator("#appframe iframe")
        for said in (
            "early: not_started",
            "I am DEMO1, settings [], stations []",
            "token: not_understood",
            "odd: not_understood",
            "nobody: app_off",
            "saved ok",
        ):
            app.get_by_text(said, exact=True).wait_for(timeout=10_000)
        assert "Off" in a.inner_text("#appstate")
        a.click("#appclose")
        assert a.locator("#appframe iframe").count() == 0
        a.check("#applist li:has-text('Notes') input")
        a.locator("#applist li:has-text('Notes') input:checked").wait_for(timeout=10_000)
        a.locator("#applist li:has-text('Notes') label", has_text="On").wait_for(timeout=10_000)
        a.click("#applist li:has-text('Notes') button:has-text('Open')")
        app.get_by_text("I am DEMO1, settings [metric], stations []").wait_for(timeout=10_000)
        app.get_by_text("nobody: no_session").wait_for(timeout=10_000)

        a.click("#imtab")  # the app stays open behind
        a.locator("#stations li", has_text="DEMO2").wait_for(timeout=60_000)
        a.fill("#connectpeer", "demo2")
        a.click("#connectform button")
        a.locator("#stations li", has_text="Connected").wait_for(timeout=60_000)
        a.click("#appstab")
        app.get_by_text("stations: DEMO2").wait_for(timeout=10_000)
        frame = next(f for f in a.frames if "/apps/" in f.url)
        frame.evaluate("sendNote('DEMO2', 'k1', 'hello')")
        app.get_by_text("result k1: not_sent status_1").wait_for(timeout=60_000)
        assert "does not have this app, or it is off" in a.inner_text("#appstate")

        b.check("#applist li:has-text('Notes') input")
        b.locator("#applist li:has-text('Notes') input:checked").wait_for(timeout=10_000)
        frame.evaluate("sendNote('DEMO2', 'k2', 'Καλησπέρα')")
        app.get_by_text("result k2: accepted null").wait_for(timeout=60_000)
        assert a.inner_text("#appstate") == ""
        b.locator("#applist li", has_text="1 new message").wait_for(timeout=10_000)
        b.click("#imtab")
        b.locator("#appstab.news").wait_for(timeout=10_000)  # a light until it is opened
        b.click("#appstab")
        # It is there for the app whenever it is opened, until the app is finished with it.
        b.click("#applist li:has-text('Notes') button:has-text('Open')")
        got = b.frame_locator("#appframe iframe")
        got.get_by_text("from DEMO1: Καλησπέρα", exact=True).wait_for(timeout=10_000)
        got.get_by_text("finished ok").wait_for(timeout=10_000)
        b.click("#appclose")
        b.locator("#applist li", has_text="new message").wait_for(state="detached")
        b.locator("#appstab.news").wait_for(state="detached")
        a.click("#imtab")
        a.click("#stations li:has-text('DEMO2') .grow")
        a.fill("#text", "And a message")
        a.click("#compose button[type=submit]")
        b.locator("#imtab.news").wait_for(timeout=60_000)
        b.click("#imtab")
        assert b.locator(".news").count() == 0
        b.click("#appstab")

        # The same app from another file: only after a yes. Then it goes, with its data.
        add_app(b, app_file(NOTES, release="1.1"))
        b.locator("#appquestion", has_text="is here already").wait_for(timeout=10_000)
        assert "1.0" in b.inner_text("#applist")
        b.click("#appyes")
        b.locator("#applist li", has_text="1.1 · QK1A").wait_for(timeout=10_000)
        b.click("#applist button:has-text('Remove')")
        b.click("#appno")
        # Notes, the four of the gateway, and EmComm above its two.
        assert b.locator("#applist li").count() == 6
        b.click("#applist button:has-text('Remove')")
        b.click("#appyes")
        b.locator("#applist li", has_text="Notes").wait_for(state="detached")
        browser.close()
    assert errors == []


@pytest.mark.timeout(240)
def test_the_demo_has_a_weather_report(demo: Any) -> None:
    port, _ = demo
    errors: list[str] = []
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a, b = browser.new_page(), browser.new_context(locale="el").new_page()
        for page, at in ((a, port), (b, port + 1)):
            page.on("pageerror", lambda e: errors.append(str(e)))
            sign_in(page, at)
            page.click("#appstab")
            assert page.is_checked("#applist input")
            page.click("#applist li button")
        app, greek = (page.frame_locator("#appframe iframe") for page in (a, b))
        app.get_by_text("No session is open.").wait_for(timeout=10_000)
        greek.get_by_text("Αποστολή αναφοράς").wait_for(timeout=10_000)
        for name in ("Αναφορά καιρού", "Χάρτης σταθμών", "Φόρμες EmComm", "Χάρτης EmComm"):
            b.locator("#applist li", has_text=name).wait_for(state="attached")
        # The operator connects without leaving the app.
        assert a.inner_text("#applink") == "Connect" and a.is_hidden("#applinks")
        a.click("#applink")
        a.fill("#appconnectpeer", "q9zz")
        a.click("#appconnectform button")
        a.locator("#applink", has_text="Q9ZZ").wait_for(timeout=10_000)
        assert "Calling" in a.inner_text("#applinktext")
        assert a.is_hidden("#applinks")  # a choice closes the menu
        a.click("#applink")
        a.locator("#appstations li", has_text="Q9ZZ").get_by_role("button").click()
        a.locator("#applink", has_text="Connect").wait_for(timeout=30_000)
        a.click("#applink")
        a.locator("#appstations li", has_text="DEMO2").wait_for(timeout=60_000)
        a.fill("#appconnectpeer", "zz")  # what is typed narrows the list
        a.locator("#appstations li", has_text="DEMO2").wait_for(state="hidden", timeout=5_000)
        a.fill("#appconnectpeer", "mo2")
        a.locator("#appstations li", has_text="DEMO2").wait_for(timeout=5_000)
        app.locator("h1, h2").first.click()  # and so does a press in the app
        a.locator("#applinks").wait_for(state="hidden", timeout=5_000)
        a.click("#applink")
        a.locator("#appstations li", has_text="DEMO2").get_by_role("button").click()
        a.locator("#applink.up", has_text="DEMO2").wait_for(timeout=60_000)
        app.locator("#to option").wait_for(state="attached", timeout=10_000)
        assert app.locator("#to").is_hidden()  # one station: nothing to choose
        # Nothing is sent on a calling frequency. The gateway of the demo knows none.
        app.locator("#note", has_text="If this is a calling frequency").wait_for(timeout=10_000)
        frame = next(f for f in a.frames if "/apps/" in f.url)
        frame.evaluate("""async () => {
          const real = ask;
          ask = async (what, more) => (what === "estimate" ? { calling: true } : real(what, more));
          await look();
          ask = real;
        }""")
        assert app.locator("#send").is_disabled()
        assert "Press DEMO2 above" in app.locator("#note").inner_text()
        frame.evaluate("look()")
        app.locator("#send:enabled").wait_for(timeout=10_000)
        app.locator("#send").click()
        assert app.locator("#reports li").count() == 0  # it asks for the temperature
        app.locator("#temperature").fill("21.5")
        app.locator("#remark").fill("Αίθριος <b>")
        app.locator("#send").click()
        app.locator("li.out", has_text="21.5 °C").get_by_text("arrived").wait_for(timeout=60_000)
        greek.locator("li.in", has_text="Αίθριος <b>").wait_for(timeout=10_000)
        # The gateway says when an app has to wait for time on the air, and may give it more.
        waits = {"on": True}

        def short(route: Any) -> None:
            app = {**route.fetch().json()[0], "goes_on_in_s": 1_500 if waits["on"] else None}
            route.fulfill(json=[app])

        a.route("**/api/v1/apps", short)
        a.route("**/api/v1/apps/1/more", lambda route: (waits.update(on=False), route.fallback()))
        a.evaluate("loadApps()")
        a.locator("#appstate", has_text=re.compile(r"goes on at \d\d:\d\d")).wait_for(
            timeout=10_000
        )
        a.click("#appmore")
        a.locator("#appmore").wait_for(state="hidden", timeout=10_000)
        assert a.inner_text("#appstate") == "" and not waits["on"]
        b.click("#appclose")
        b.wait_for_timeout(1_500)
        assert "νέο μήνυμα" not in b.inner_text("#applist")
        b.click("#applist li button")
        greek.locator("li.in", has_text="Αίθριος <b>").wait_for(timeout=10_000)  # it was kept
        a.click("#appclose")
        a.click("#applist li button")  # and so was what was sent, with what became of it
        app.locator("li.out", has_text="Αίθριος <b>").get_by_text("arrived").wait_for(
            timeout=10_000
        )
        browser.close()
    assert errors == []


@pytest.mark.timeout(300)
def test_the_smallest_app_of_the_guide_works(demo: Any) -> None:
    port, _ = demo
    file = {"name": "hello.html", "mimeType": "text/html", "buffer": smallest_app()}
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a, b = browser.new_page(), browser.new_page()
        for page, at in ((a, port), (b, port + 1)):
            sign_in(page, at)
            add_app(page, file)
            row = page.locator("#applist li", has_text="Hello")
            row.wait_for(timeout=10_000)
            row.locator("input").check()
            row.locator("input:checked").wait_for(timeout=10_000)
            row.get_by_role("button", name="Open").click()
        a.click("#applink")
        a.fill("#appconnectpeer", "demo2")
        a.click("#appconnectform button")
        a.locator("#applink.up", has_text="DEMO2").wait_for(timeout=90_000)
        a.wait_for_timeout(500)  # the app has heard of it
        a.frame_locator("#appframe iframe").locator("#hello").click()
        there = b.frame_locator("#appframe iframe")
        there.get_by_text("DEMO1: Hello over HF").wait_for(timeout=60_000)
        browser.close()


@pytest.mark.timeout(300)
def test_four_in_a_row_is_played_between_two_stations(demo: Any) -> None:
    port, _ = demo
    errors: list[str] = []
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a, b = browser.new_page(), browser.new_page()
        for page, at in ((a, port), (b, port + 1)):
            page.on("pageerror", lambda e: errors.append(str(e)))
            sign_in(page, at)
            add_app(page, Path(__file__).parents[2] / "apps/four-in-a-row.html")
            row = page.locator("#applist li", has_text="Four in a row")
            row.wait_for(timeout=10_000)
            row.locator("input").check()
            row.locator("input:checked").wait_for(timeout=10_000)
            row.get_by_role("button", name="Open").click()
        here, there = (page.frame_locator("#appframe iframe") for page in (a, b))
        here.get_by_text("No session is open.").wait_for(timeout=10_000)
        a.click("#applink")
        a.fill("#appconnectpeer", "demo2")
        a.click("#appconnectform button")
        a.locator("#applink.up", has_text="DEMO2").wait_for(timeout=90_000)
        for n in range(3):
            here.locator(".column").nth(3).click(timeout=60_000)
            there.locator("#turn", has_text="Your turn.").wait_for(timeout=60_000)
            if n == 1:  # the game is there again after the app was closed
                b.click("#appclose")
                again = b.locator("#applist li", has_text="Four in a row")
                again.get_by_role("button", name="Open").click()
                there.locator("#turn", has_text="Your turn.").wait_for(timeout=10_000)
                assert there.locator("#board .mine").count() == 1
            there.locator(".column").nth(4).click()
            here.locator("#turn", has_text="Your turn.").wait_for(timeout=60_000)
        here.locator(".column").nth(3).click()
        there.locator("#turn", has_text="DEMO1 won.").wait_for(timeout=60_000)
        assert here.locator("#turn").inner_text() == "You won!"
        assert there.locator("#board .four").count() == 4

        # It is not played on a calling frequency.
        frame = next(f for f in a.frames if "/apps/" in f.url)
        here.locator("#new:enabled").click()
        here.locator("#state", has_text="If this is a calling frequency").wait_for(timeout=10_000)
        frame.evaluate("calling = true; show()")
        here.locator("#state", has_text="not played on a calling frequency").wait_for()
        assert here.locator(".column:enabled").count() == 0
        frame.evaluate("look()")
        here.locator(".column:enabled").first.wait_for()

        # What comes is checked, and a record that comes twice or late changes nothing.
        frame = next(f for f in b.frames if "/apps/" in f.url)
        assert frame.evaluate("play('0000000') === null && play('33334444').four === null")
        assert frame.evaluate("""() => {
          const was = games.DEMO1.id, now = () => games.DEMO1.id + ":" + games.DEMO1.moves;
          const end = now(), seen = [];
          for (const text of ["", "x:1", was + ":3", was + ":9"]) take("DEMO1", text);
          seen.push(now() === end);
          take("DEMO1", "ffffff:2"); // a new game
          take("DEMO1", was + ":343434334"); // of the game that was left
          seen.push(now() === "ffffff:2");
          games.X = { id: "aaaaaa", moves: "1", first: true }; // both began at once
          take("X", "bbbbbb:2");
          seen.push(games.X.id === "aaaaaa");
          take("X", "999999:2");
          seen.push(games.X.id === "999999");
          return seen.every(Boolean);
        }""")
        browser.close()
    assert errors == []


def frame_of(page: Any) -> Any:
    return next(f for f in page.frames if "/apps/" in f.url)


@pytest.mark.timeout(300)
def test_the_map_shows_who_was_heard_and_where(demo: Any) -> None:
    # Decision 0171: DEMO2 says its locator in its beacon, and the app needs no session.
    port, _ = demo
    errors: list[str] = []
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a = browser.new_context(color_scheme="dark").new_page()
        a.on("pageerror", lambda e: errors.append(str(e)))
        sign_in(a, port)
        a.click("#appstab")
        a.locator("#applist li", has_text="Station map").get_by_role("button", name="Open").click()
        app = a.frame_locator("#appframe iframe")
        row = app.locator("#stations li", has_text="DEMO2")
        row.get_by_text("1535 km, 334°").wait_for(timeout=60_000)
        assert "JO62" in row.inner_text() and app.locator("#ask").is_hidden()
        frame = frame_of(a)
        assert frame.evaluate("world.length") > 1_000  # the coastlines are read
        # No line goes from one side of the world to the other through the empty Pacific.
        empty = "([lon, lat]) => lat > 5 && lat < 15 && lon > -150 && lon < -100"
        assert not frame.evaluate(f"world.some((l) => l.points.some({empty}))")
        way = "from({ lon: -0.128, lat: 51.507 }, -74.006, 40.713)"  # New York from London
        assert abs(frame.evaluate(f"{way}.km") - 5_570) < 5
        assert abs(frame.evaluate(f"{way}.bearing / RAD") + 360 - 288) < 1
        assert frame.evaluate("place('ZZ10') === null && place('KN10A') === null")
        # The app gets the page's colours in browsers that take them from the frame.
        frame_scheme = "getComputedStyle($('appframe').querySelector('iframe')).colorScheme"
        assert "dark" in a.evaluate(frame_scheme)
        # A callsign, in the list or on the map, puts that station in the middle, and back.
        name = row.get_by_role("button", name="DEMO2")
        name.click()
        assert frame.evaluate("middle") == "DEMO2" == frame.evaluate("names[0].callsign")
        assert frame.evaluate("Math.round(from(origin, me.lon, me.lat).km)") == 1535
        spot = frame.evaluate("({ x: names[0].x, y: names[0].y })")
        app.locator("#map").click(position=spot)
        assert frame.evaluate("middle") is None and frame.evaluate("origin === me")
        name.click()
        app.locator("#all").click()
        assert frame.evaluate("middle") is None and frame.evaluate("range") == 0
        # The locator of any place: of a town by its name, and of what is pressed.
        found = app.locator("#found")
        for text, locator in (("kozani", "KN00VH"), ("Κοζάνη", "KN00VH"), ("sao paulo", "GG66QK")):
            app.locator("#where").fill(text)
            app.locator("#where").press("Enter")
            sync_api.expect(found.locator("b")).to_have_text(locator)
        app.locator("#where").fill("Tripoli")  # the nearer one first
        app.locator("#go").click()
        sync_api.expect(found).to_contain_text("KM17")
        app.locator("#go").click()
        sync_api.expect(found).to_contain_text("JM62")
        app.locator("#where").fill("kn10lp")
        app.locator("#go").click()
        sync_api.expect(found).to_contain_text("near Kalamariá")
        for _ in range(8):
            app.locator("#closer").click()
        assert frame.evaluate("edge()") == 20
        size = frame.evaluate("({ w: $('map').clientWidth, h: $('map').clientHeight })")
        north = {"x": size["w"] / 2, "y": size["h"] / 4}  # about 10 km
        app.locator("#map").click(position=north)
        sync_api.expect(found.locator("b")).to_have_text("KN10LR")
        for lat, lon, whole in ((41.714775, -72.727260, "FN31PR"), (-33.86, 151.21, "QF56OD")):
            assert frame.evaluate(f"locatorOf({lon}, {lat}, 6)") == whole
        there = "toward({ lon: -0.128, lat: 51.507 }, 5570, -72 * RAD)"  # New York again
        assert abs(frame.evaluate(f"{there}.lat") - 40.7) < 0.5
        assert abs(frame.evaluate(f"{there}.lon") + 74) < 0.5
        app.locator("#all").click()
        assert frame.evaluate("spot === null && origin === me") and found.inner_text() == ""
        # The operator takes his locator away: the app asks for one, which it keeps to itself.
        a.click("#appclose")
        a.evaluate("api('POST', '/api/v1/beacon/place', { locator: null })")
        a.locator("#applist li", has_text="Station map").get_by_role("button", name="Open").click()
        app.locator("#ask").wait_for(timeout=10_000)
        assert frame_of(a).evaluate("edge()") > 20_000  # the whole world
        app.locator("#where").fill("kn1")
        app.locator("#go").click()
        app.get_by_text("Not found").wait_for(timeout=10_000)
        app.locator("#where").fill("kn10")
        app.locator("#where").press("Enter")
        app.locator("#use").click()
        row.get_by_text("1535 km, 334°").wait_for(timeout=10_000)
        a.evaluate("api('POST', '/api/v1/beacon/place', { locator: 'KN10' })")
        browser.close()
    assert errors == []


@pytest.mark.timeout(300)
def test_two_stations_keep_a_map_of_points(demo: Any) -> None:
    port, _ = demo
    errors: list[str] = []
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a, b = browser.new_page(), browser.new_page()
        for page, at in ((a, port), (b, port + 1)):
            page.on("pageerror", lambda e: errors.append(str(e)))
            sign_in(page, at)
            page.click("#appstab")
            row = page.locator("#applist li", has_text="EmComm Map")  # it comes with the gateway
            row.locator("input:checked").wait_for(timeout=10_000)
            row.get_by_role("button", name="Open").click()
        here, there = (page.frame_locator("#appframe iframe") for page in (a, b))
        here.get_by_text("No session is open.").wait_for(timeout=10_000)

        # A point at coordinates that were typed, before there is a session.
        here.locator("#where").fill("nowhere at all")
        here.locator("#go").click()
        here.locator("#heretext", has_text="Not found").wait_for()
        here.locator("#where").fill("38\u00b007'24\"N 23\u00b034'04\"E")
        here.locator("#go").click()
        here.locator("#heretext", has_text="38.12333, 23.56778").wait_for()
        here.locator("#add").click()
        here.get_by_role("button", name="Fire", exact=True).click()
        here.locator("#name").fill("Pine wood")
        here.locator("#note").fill("Access from the south")
        here.locator("#radius").fill("500")
        here.locator("#done").click()
        here.locator("#points li", has_text="Pine wood").wait_for(timeout=10_000)
        here.locator("#points li", has_text="Not sent yet").wait_for()
        here.locator("#stations", has_text="No session is open.").get_by_text(
            "Not sent yet: 1."
        ).wait_for(timeout=10_000)
        a.click("#applink")
        a.fill("#appconnectpeer", "demo2")
        a.click("#appconnectform button")
        a.locator("#applink.up", has_text="DEMO2").wait_for(timeout=90_000)
        here.locator("#stations", has_text="1 to send to DEMO2, about").wait_for(timeout=10_000)
        here.locator("#stations button").click()
        here.locator("#points li", has_text="On the way to DEMO2").wait_for(timeout=10_000)
        here.locator("#stations", has_text="DEMO2 has every point.").wait_for(timeout=60_000)
        here.locator("#points li", has_text="✓ Delivered to DEMO2").wait_for()
        assert here.get_by_text("Not sent yet").count() == 0
        assert there.locator("#points .arrived").count() == 0  # it came from there

        # The closed group says what waits in it, also after the page was loaded anew.
        b.click("#appclose")
        group = b.locator("#applist .group")
        inside = b.locator("#applist li.ingroup")
        assert group.get_attribute("aria-expanded") == "true" and inside.count() == 2
        group.click()
        b.reload()
        b.click("#appstab")
        group.wait_for()
        assert group.get_attribute("aria-expanded") == "false" and inside.first.is_hidden()
        here.locator("#points button").click()
        here.locator("#change").click()
        here.locator("#note").fill("Access from the north")
        here.locator("#done").click()
        here.locator("#stations button").click()
        group.get_by_text("1 new message").wait_for(timeout=60_000)
        group.click()
        inside.get_by_text("1 new message").wait_for()
        inside.filter(has_text="EmComm Map").get_by_role("button", name="Open").click()

        # The other station changes it, and sends that by itself.
        there.locator("#points li", has_text="Pine wood").get_by_text("new").wait_for()
        there.locator("#stations", has_text="DEMO1 has every point.").wait_for(timeout=10_000)
        there.locator("#bythemselves").check()
        there.locator("#points button").click()
        there.get_by_text("radius 500 m").wait_for()
        there.get_by_role("button", name="Mark as resolved").click()
        here.locator("#none").wait_for(timeout=60_000)  # only what is open is shown
        here.locator("#which").select_option("all")
        here.locator("#points li", has_text="Resolved").get_by_text("DEMO2").wait_for()
        there.locator("#show", has_text="✓ Delivered to DEMO1").wait_for(timeout=10_000)

        # What it changes without a session goes by itself when the next one opens.
        a.click("#applink")
        a.locator("#appstations li", has_text="DEMO2").get_by_role("button").click()
        there.get_by_text("No session is open.").wait_for(state="attached", timeout=60_000)
        there.get_by_role("button", name="Reopen").click()
        here.get_by_text("No session is open.").wait_for(timeout=60_000)
        a.locator("#applink", has_text="Connect").wait_for(timeout=30_000)
        if a.is_hidden("#applinks"):
            a.click("#applink")
        a.fill("#appconnectpeer", "demo2")
        a.click("#appconnectform button")
        here.locator("#points li", has_text="Resolved").wait_for(state="detached", timeout=90_000)

        # Removed here, and then there. It is kept over a restart of the app.
        here.locator("#points button").click()
        here.locator("#remove").click()
        here.locator("#remove", has_text="Really").click()
        here.locator("#stations button").click()
        there.locator("#list").wait_for(timeout=60_000)
        a.click("#appclose")
        row = a.locator("#applist li", has_text="EmComm Map")
        row.get_by_role("button", name="Open").click()
        here.locator("#stations", has_text="DEMO2 has every point.").wait_for(timeout=60_000)
        assert frame_of(a).evaluate("[...points.values()].map((p) => p.state + p.count)") == ["x5"]

        # What comes is checked, and every order of the versions ends with the same one.
        asked = (Path(__file__).parent / "apps/map.js").read_text(encoding="utf-8")
        found = frame_of(b).evaluate(asked)
        assert found[:9] == [True, "SV1TEU", "later", True, "2.3.B", True, True, None, True]
        assert found[9:] == ["2.3.B", 1, 2, 250]
        browser.close()
    assert errors == []


def test_the_list_of_apps_is_put_in_order(demo: Any) -> None:
    port, _ = demo
    errors: list[str] = []
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        page = browser.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        sign_in(page, port)
        page.click("#appstab")
        rows = page.locator("#applist li")
        rows.nth(5).wait_for()

        def order() -> str:
            names = rows.locator(".who").all_inner_texts()
            return " ".join("".join(w[0] for w in n.split()) for n in names)

        def drag(row: int, to: int, part: float, steps: int = 12) -> None:
            start = rows.nth(row).locator(".handle").bounding_box()
            end = rows.nth(to).bounding_box()
            page.mouse.move(start["x"] + 9, start["y"] + 9)
            page.mouse.down()
            page.mouse.move(start["x"] + 9, end["y"] + end["height"] * part, steps=steps)
            page.evaluate("loadApps()")  # the list is not made anew under the pointer
            page.wait_for_timeout(300)
            assert page.locator("#applist .moving").count() > 0
            page.mouse.up()
            assert page.locator("#applist .moving").count() == 0

        assert order() == "Wr E EM EF FT Sm"  # the weather report first, then the gateway's own
        drag(5, 0, 0.2)
        assert order() == "Sm Wr E EM EF FT"
        drag(4, 0, 0.1)  # an app of the group stays in it
        assert order() == "Sm Wr E EF EM FT"
        drag(2, 0, 0.2, steps=1)  # the group goes as one, and so does a closed one
        assert order() == "E EF EM Sm Wr FT"
        page.locator("#applist .group").click()
        drag(0, 5, 0.9)
        assert order() == "Sm Wr FT E EF EM"

        # By the keyboard too, which stays on the row. The browser remembers it all.
        rows.nth(2).locator(".handle").focus()
        for key in ("ArrowUp", "ArrowUp", "ArrowUp", "ArrowDown"):
            page.keyboard.press(key)
        assert order() == "Sm FT Wr E EF EM"
        page.reload()
        page.click("#appstab")
        rows.nth(5).wait_for(state="attached")
        assert order() == "Sm FT Wr E EF EM"
        browser.close()
    assert errors == []


@pytest.mark.timeout(180)
def test_a_newer_file_of_an_app_is_offered(demo: Any) -> None:
    """The demo looks for nothing, so the answers of a gateway that does are put in its place."""
    port, _ = demo
    errors: list[str] = []
    asked: list[tuple[str, Any]] = []
    newer = {
        "release": "1.1",
        "author": "SV2ABC",
        "licence": "MIT",
        "server": "b.example.net",
        "digest": "d" * 64,
    }
    now: dict[str, Any] = {"server": "apps.example.org", "looks": False, "newer": None}

    def listed(route: Any) -> None:
        if route.request.method != "GET":  # a file is added
            answer = route.fetch()
            route.fulfill(status=answer.status, json={**answer.json(), **now})
            return
        every = route.fetch().json()
        route.fulfill(json=[*every[:-1], {**every[-1], **(now if len(every) > 5 else {})}])

    def told(change: dict[str, Any]) -> Any:
        def answer(route: Any) -> None:
            what = route.request.url.rsplit("/", 1)[1]
            asked.append((what, route.request.post_data_json))
            now.update(change if what == "update" or route.request.post_data_json["looks"]
                       else {"looks": False, "newer": None})  # fmt: skip
            route.fulfill(json={"server": now["server"], "looks": now["looks"], "name": "Notes"})

        return answer

    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a = browser.new_page()
        a.on("pageerror", lambda e: errors.append(str(e)))
        sign_in(a, port)
        a.route("**/api/v1/apps", listed)
        a.route("**/api/v1/apps/*/looks", told({"looks": True, "newer": newer}))
        a.route(
            "**/api/v1/apps/*/update",
            told({"release": "1.1", "looks": False, "newer": None, "server": "b.example.net"}),
        )
        add_app(a, app_file(NOTES, licence="AGPL-3.0-or-later"))
        question, row = a.locator("#appquestion"), a.locator("#applist li", has_text="Notes")
        question.get_by_text("apps.example.org").wait_for(timeout=10_000)
        assert "your internet address" in question.inner_text() and a.is_hidden("#newerpill")
        a.click("#appno")
        assert asked == []
        row.get_by_role("button", name="Check for updates").click()
        a.click("#appyes")
        row.get_by_text("Release 1.1 is available.").wait_for(timeout=10_000)
        assert asked == [("looks", {"looks": True})]
        a.click("#newerpill")
        assert "Notes" in a.inner_text("#newerapps")
        a.click("#statusclose")
        # What else changes is said before it is replaced, and its new server is asked about.
        row.get_by_role("button", name="Update").click()
        for text in ("from release 1.0 to 1.1", "is now SV2ABC", "is now MIT", "b.example.net"):
            assert text in question.inner_text()
        a.click("#appyes")
        question.get_by_text("Notes names a server for its newest file: b.example.net").wait_for(
            timeout=10_000
        )
        assert asked[1:] == [("update", {"digest": "d" * 64})] and a.is_hidden("#newerpill")
        a.click("#appno")
        a.locator("#applist li", has_text="1.1 · QK1A").wait_for(timeout=10_000)
        browser.close()
    assert errors == []


def until(frame: Any, true: str) -> None:
    """An app's box lets nothing be evaluated later, which the browser's own waiting needs."""
    for _ in range(100):
        if frame.evaluate(f"Boolean({true})"):
            return
        frame.page.wait_for_timeout(100)
    raise AssertionError(true)


def vector_tile(z: int, x: int, y: int) -> bytes:
    """A road through the middle of every tile, and a town in one of them."""

    def part(number: int, body: bytes | int) -> bytes:
        def size(n: int) -> bytes:
            return bytes([n]) if n < 128 else bytes([n & 127 | 128]) + size(n >> 7)

        if isinstance(body, int):
            return size(number << 3) + size(body)
        return size(number << 3 | 2) + size(len(body)) + body

    def layer(name: bytes, kind: bytes, shape: int, geometry: list[int], called: bytes) -> bytes:
        feature = part(2, bytes([0, 0, 1, 1, 2, 2])) + part(3, shape) + part(4, bytes(geometry))
        keys = part(3, b"kind") + part(3, b"name") + part(3, b"min_zoom")
        values = part(4, part(1, kind)) + part(4, part(1, called))
        values += part(4, part(6, 7 * 2))  # 7, as a number with its sign is written
        return part(3, part(1, name) + part(2, feature) + keys + values + part(5, 64))

    road = layer(b"roads", b"highway", 2, [9, 0, 64, 10, 128, 1, 0], b"A1")
    town = layer(b"places", b"locality", 1, [9, 64, 64], b"Roadtown")
    return road + (town if (z, x, y) == (7, 72, 49) else b"")


@pytest.mark.timeout(300)
def test_a_map_with_roads_is_shown(demo: Any, tmp_path: Path) -> None:
    port, _ = demo
    errors: list[str] = []
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a = browser.new_page()
        a.on("pageerror", lambda e: errors.append(str(e)))
        sign_in(a, port)
        a.click("#appstab")
        row = a.locator("#applist li", has_text="EmComm Map")
        row.locator("input:checked").wait_for(timeout=10_000)
        row.get_by_role("button", name="Open").click()
        app = a.frame_locator("#appframe iframe")
        app.get_by_text("No session is open.").wait_for(timeout=10_000)
        assert frame_of(a).evaluate("roads") is None

        # Getting one, with a gateway that answers as if there were internet.
        folder = tmp_path / "data/maps"
        work: dict[str, Any] = {"name": "KM18 50 km", "state": "looking", "bytes": 0, "done": 0}
        says: dict[str, Any] = {"folder": str(folder), "maps": [], "work": None}
        asked: list[Any] = []

        def answer(route: Any) -> None:
            request = route.request
            if request.method == "POST":
                asked.append((request.url.rsplit("/", 1)[1], request.post_data_json))
                says["work"] = None if request.url.endswith("end") else {**work, "why": ""}
            route.fulfill(json=says)

        a.route("**/api/v1/maps", answer)
        a.route("**/api/v1/maps/agree", answer)
        assert a.is_hidden("#status")
        app.get_by_role("button", name="Get a map of your region").click()  # in the app's map
        a.locator("#mapsadvanced").wait_for(timeout=10_000)
        assert a.input_value("#mapplace") == "KN10"  # the station's own
        a.fill("#mapplace", "KM18")
        a.click("#maplook")
        a.locator("#maptext", has_text="Looking for KM18 50 km").wait_for()
        assert asked == [("maps", {"locator": "KM18", "km": 50})] and a.is_hidden("#mapform")
        says["work"] |= {"state": "found", "bytes": 38_400_000}
        a.locator("#maptext", has_text="KM18 50 km: about 38 MB.").wait_for(timeout=10_000)
        work |= {"state": "getting", "bytes": 38_400_000, "done": 12_000_000}
        a.click("#mapget")
        a.locator("#maptext", has_text="12 MB of 38 MB").wait_for(timeout=10_000)
        says["work"] |= {"state": "failed", "why": "no_answer"}
        a.locator("#maptext", has_text="Is there an internet connection?").wait_for(timeout=10_000)
        a.unroute("**/api/v1/maps")
        a.unroute("**/api/v1/maps/agree")

        # A file in the folder is a map. Its roads are in the app, closer than it goes as well.
        folder.mkdir(parents=True)
        (folder / "test.pmtiles").write_bytes(world(7, content=vector_tile))
        a.click("#statusclose")
        a.click("#statusbutton")
        a.locator("#maps li", has_text="test").wait_for(timeout=10_000)
        a.click("#statusclose")
        app.locator("#from", has_text="OpenStreetMap").wait_for(timeout=10_000)
        app.get_by_text("No session is open.").wait_for(timeout=10_000)
        assert app.locator("#noroads").is_hidden()  # it was told, and is still open
        frame = frame_of(a)
        frame.evaluate("centre = { x: 72.5 / 128, y: 49.5 / 128 }, level = 8; draw()")
        until(frame, "tiles.get('7/72/49')?.labels.length === 2")
        assert frame.evaluate("tiles.get('7/72/49').labels.find((l) => !l.road).from") == 7
        until(frame, "[...tiles.values()].every(Boolean) && asked === 0")
        ink = """() => { paint(); const at = (x, y) => c.getImageData(x, y, 1, 1).data.join();
          const wide = canvas.width / 2 + 100 * devicePixelRatio, tall = canvas.height / 2;
          return at(wide, tall) !== at(wide, tall - 30 * devicePixelRatio); }"""
        assert frame.evaluate(ink)
        frame.evaluate("level = 12; draw()")
        until(frame, "tiles.size > 20 || asked === 0")
        assert frame.evaluate(ink)
        assert frame.evaluate(
            "(() => { try { readTile(new Uint8Array([26, 200, 1])); } catch { return true; } })()"
        )
        a.click("#statusbutton")
        a.click("#mapstab")

        # Another page with the same app open hears of it as well, both ways.
        b = browser.new_page()
        b.on("pageerror", lambda e: errors.append(str(e)))
        sign_in(b, port)
        b.click("#appstab")
        b.locator("#applist li", has_text="EmComm Map").get_by_role("button", name="Open").click()
        other = b.frame_locator("#appframe iframe")
        other.locator("#from", has_text="OpenStreetMap").wait_for(timeout=10_000)
        assert other.locator("#noroads").is_hidden()
        a.locator("#maps li", has_text="test").get_by_role("button", name="Remove").click()
        other.get_by_text("This map has no roads yet.").wait_for(timeout=10_000)
        (folder / "test.pmtiles").write_bytes(world(7, content=vector_tile))
        a.click("#statusclose")
        a.click("#statusbutton")
        other.locator("#noroads").wait_for(state="hidden", timeout=10_000)
        b.close()

        # Close to a place that is in none of the maps, the app says so and offers one for it.
        frame.evaluate("roads.areas = [[23, 37, 24, 38]]; level = 8; draw()")
        place = "centre = project({}, {}); level = {}; draw()"
        for lon, lat, close, says_so in (
            (23.5, 37.5, 12, False),
            (22.4, 38.1, 12, True),
            (22.4, 38.1, 8, False),
            (22.95, 37.5, 12, False),  # its edge is in the picture
        ):
            frame.evaluate(place.format(lon, lat, close))
            until(frame, "!planned")
            assert frame.evaluate("!$('noroads').hidden") is says_so, (lon, lat, close)
        frame.evaluate("roads.areas = [[179, -18, 181, -16]]")
        for lon, says_so in ((-179.5, False), (179.5, False), (-178, True)):
            frame.evaluate(place.format(lon, -17, 12))
            until(frame, "!planned")
            assert frame.evaluate("!$('noroads').hidden") is says_so, lon
        # A map that is in a part of the picture leaves the names of the app in the rest.
        names = """(roads) => { const found = [], write = c.fillText.bind(c);
          centre = project(23.7, 38); level = 9;
          c.fillText = (text, ...at) => { found.push(text); write(text, ...at); };
          paintPlaces(canvas.clientWidth, canvas.clientHeight, [], roads); delete c.fillText;
          return found; }"""
        everywhere, in_the_rest = (
            frame.evaluate(names, []),
            frame.evaluate(names, [{"at": [8, 144, 98]}]),
        )
        assert "Athens" in everywhere
        assert "Athens" not in in_the_rest and len(in_the_rest) > 2
        frame.evaluate("roads.areas = [[23, 37, 24, 38]]; " + place.format(22.4, 38.05, 12))
        a.click("#statusclose")
        app.get_by_text("Your maps have no roads for this place.").wait_for(timeout=10_000)
        app.get_by_role("button", name="Get a map of this place").click()
        a.locator("#mapsadvanced").wait_for(timeout=10_000)
        assert a.input_value("#mapplace") == "KM18EB"

        a.locator("#maps li", has_text="test").get_by_role("button", name="Remove").click()
        a.locator("#maps li").wait_for(state="detached", timeout=10_000)
        app.locator("#noroads").wait_for(timeout=10_000)
        browser.close()
    assert errors == []


@pytest.fixture
def outside() -> Iterator[tuple[int, str, set[str]]]:
    """The rest of the world: an HTTP server and a UDP port, and what reached them. ``/open``
    has the page that wants out in a frame with no policy."""
    reached: set[str] = set()

    class Net(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            what = self.path.strip("/")
            body = b""
            if what == "open":
                body = b"<!doctype html><iframe sandbox=allow-scripts src=/weak></iframe>"
            elif what == "weak":
                page = f"<!doctype html><body><p>x</p><script>{escape(port, stun)}</script>"
                body = page.encode()
            else:
                reached.add(what)
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_POST = do_GET

        def log_message(self, *args: Any) -> None: ...

    server = ThreadingHTTPServer(("127.0.0.1", 0), Net)
    port = server.server_address[1]
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.bind(("0.0.0.0", 0))
    stun = f"{own_address()}:{udp.getsockname()[1]}"

    def hear() -> None:
        while True:
            try:
                data = udp.recvfrom(2048)[0]
            except OSError:
                return
            if data == b"end":
                return
            reached.add("webrtc")

    threads = [threading.Thread(target=f, daemon=True) for f in (server.serve_forever, hear)]
    for thread in threads:
        thread.start()
    yield port, stun, reached
    server.shutdown()
    server.server_close()
    udp.sendto(b"end", ("127.0.0.1", udp.getsockname()[1]))
    threads[1].join(5)
    udp.close()


@pytest.mark.timeout(180)
def test_an_app_does_not_get_out_of_its_box(demo: Any, outside: Any) -> None:
    port, _ = demo
    net, stun, reached = outside
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a = browser.new_page()
        sign_in(a, port)
        add_app(a, app_file(escape(net, stun)))
        a.click("#applist li:has-text('Notes') button:has-text('Open')")
        body = a.frame_locator("#appframe iframe").locator("body[data-said]")
        body.wait_for(timeout=15_000)
        said = json.loads(body.get_attribute("data-said"))
        a.wait_for_timeout(5_000)  # it tries to leave by itself at the end
        assert reached == set()
        secrets = ("page", "token", "storage", "cookies", "window")
        assert {said[name] for name in secrets} == {"blocked"}
        assert {v for k, v in said.items() if k.startswith("webrtc")} <= {"blocked", "tried"}
        assert said["webrtc"] == said["webrtc, blank frame"] == "blocked"
        assert a.url == f"http://127.0.0.1:{port}/" and len(a.context.pages) == 1
        assert a.locator("#stream.ok").count() == 1  # the page itself goes on

        # The same page in a weak box gets out, or the test would prove nothing.
        a.goto(f"http://127.0.0.1:{net}/open")
        a.wait_for_timeout(3_000)
        assert {"webrtc", "fetch", "image", "script", "websocket", "handler"} <= reached
        browser.close()


@pytest.mark.timeout(400)
def test_forms_go_between_two_stations(demo: Any) -> None:
    """The app asks for what decision 0176 gives: a call, an estimate, a place for what it
    keeps, a file for the computer."""
    port, _ = demo
    errors: list[str] = []
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a, b = browser.new_page(), browser.new_page()
        for page, at in ((a, port), (b, port + 1)):
            page.on("pageerror", lambda e: errors.append(str(e)))
            sign_in(page, at)
            page.click("#appstab")
            row = page.locator("#applist li", has_text="Forms")  # it comes with the gateway
            row.locator("input:checked").wait_for(timeout=10_000)
            row.get_by_role("button", name="Open").click()
        here, there = (page.frame_locator("#appframe iframe") for page in (a, b))
        here.locator("#none", has_text="No forms yet.").wait_for(timeout=10_000)
        here.get_by_role("button", name="Check-in").click()
        fields = here.locator("#fields")
        for name, text in (("Name", "Μαρία"), ("Place", "Village school"), ("Operators", "2")):
            fields.get_by_label(name).fill(text)
        fields.get_by_label("Power from").select_option("Battery")
        fields.get_by_label("Remarks").fill("one\ntwo")
        here.get_by_label("This is an exercise").check()

        # The operator is asked for the call. After a No it is not asked again at once.
        here.locator("#to").fill("demo2")
        here.locator("#call").click()
        a.locator("#appasktext", has_text="Forms asks you to call DEMO2.").wait_for()
        assert a.locator("#appaskyes").is_disabled()  # not by a press meant for the app
        a.click("#appaskno")
        a.locator("#appask").wait_for(state="hidden")
        here.locator("#call").click()
        a.wait_for_timeout(500)
        assert a.locator("#appask").is_hidden() and a.locator("#applink.up").count() == 0
        a.evaluate("apps.open.refused = {}")
        here.locator("#call").click()
        a.click("#appaskyes")
        a.locator("#applink.up", has_text="DEMO2").wait_for(timeout=90_000)

        here.locator("#cost", has_text="s on the air").wait_for(timeout=10_000)
        here.locator("#send").click()
        here.locator("#state", has_text="It arrived.").wait_for(timeout=90_000)
        there.locator("#forms button", has_text="Check-in: Village school").click(timeout=20_000)
        shown = there.locator("#values").inner_text()
        assert there.locator("#isexercise").is_visible()
        assert "Number DEMO1 1" in there.locator("#who").inner_text()
        assert "Μαρία" in shown and "Battery" in shown and "one\ntwo" in shown

        # The other operator answers, and the answer is shown with the form.
        there.locator("#answer").click()
        assert there.locator("#aboutwhat").inner_text() == "About: Check-in: Village school"
        assert there.locator("#to").input_value() == "DEMO1"
        assert there.locator("#exercise").is_checked() and there.locator("#exercise").is_disabled()
        there.locator("#fields").get_by_label("Status").select_option("Agreed")
        there.locator("#send:enabled").click()
        there.locator("#state", has_text="It arrived.").wait_for(timeout=90_000)
        here.locator("#values", has_text="Agreed (DEMO2").wait_for(timeout=20_000)
        there.locator("#back").click()
        there.locator("#forms button", has_text="Check-in: Village school").click()

        # A longer one says how far it is, and is withdrawn.
        here.locator("#back").click()
        here.get_by_role("button", name="Message").click()
        # Packing does not make this short enough to be there before it is cancelled.
        long = base64.b64encode(random.Random(1).randbytes(2_900)).decode()
        here.locator("#fields").get_by_label("Text").fill(long)
        here.locator("#send:enabled").click()
        here.locator("#state", has_text="parts are there").wait_for(timeout=120_000)
        here.locator("#cancel").click()
        here.locator("#state", has_text="You cancelled it.").wait_for(timeout=120_000)
        here.locator("#again").wait_for()

        # A form that is passed on stays as it is, and is not kept twice.
        there.locator("#pass").click()
        assert there.locator("#fields input").first.is_disabled()
        there.locator("#to").fill("demo1")
        there.locator("#send:enabled").click()
        there.locator("#state", has_text="It arrived.").wait_for(timeout=90_000)
        here.locator("#back").click()
        a.wait_for_timeout(500)
        assert here.locator("#forms button", has_text="Check-in: Village school").count() == 1
        there.locator("#back").click()
        there.locator("#forms button", has_text="From DEMO1").first.click()

        # A form that came by another station is answered there. That station passes the answer
        # on, and it is shown with the form. Nothing sends it further by itself.
        frame = next(f for f in a.frames if "/apps/" in f.url)
        assert frame.evaluate("""async () => {
          const mine = forms.find((f) => f.code === "C" && f.to);
          const answer = { code: "A", origin: "Q3CC", count: 4, written: 9, exercise: false,
            values: ["d", "by way of Q2BB"] };
          const come = (id, about) => receive({ id: 999, from: "Q2BB", arrived: 10,
            data: pack({ ...answer, id, about }) });
          const shown = () => around(mine).flat().join().includes("Done, by way of Q2BB (Q3CC");
          await come("00000001", mine.id + ":Q9ZZ"); // another station's form, the same identity
          const other = shown();
          await come("00000002", mine.id + ":" + mine.origin);
          const came = forms.find((f) => f.id === "00000002");
          return !other && shown() && details(came).includes("Passed on by Q2BB");
        }""")
        # Its number is not given again when the form is deleted.
        assert (
            frame.evaluate("""async () => {
          const mine = forms.filter((f) => f.origin === me);
          for (const f of mine) await ask("forget", { name: f.item });
          return last;
        }""")
            == 2
        )
        a.click("#appclose")
        a.locator("#applist li", has_text="Forms").get_by_role("button", name="Open").click()
        here.get_by_role("button", name="Message").wait_for(timeout=10_000)
        frame = next(f for f in a.frames if "/apps/" in f.url)
        kept = "ready.then(() => [last, forms.filter((f) => f.origin === me).length])"
        assert frame.evaluate(kept) == [2, 0]

        # A file goes to the computer once the operator agrees.
        there.locator("#file").click()
        b.locator("#appasktext", has_text="Check-in DEMO1 1.txt").wait_for()
        with b.expect_download() as download:
            b.click("#appaskyes")
        saved = Path(download.value.path()).read_text(encoding="utf-8-sig")
        assert "Village school" in saved and "Battery" in saved

        # What the app kept is there when it is opened again.
        b.click("#appclose")
        b.locator("#applist li", has_text="Forms").get_by_role("button", name="Open").click()
        there.locator("#forms button", has_text="Check-in: Village school").first.wait_for(
            timeout=10_000
        )
        assert there.locator("#forms li").count() == 3 and there.locator("#forms .new").count() == 0

        # What comes is checked.
        frame = next(f for f in b.frames if "/apps/" in f.url)
        assert frame.evaluate("""() => {
          const bytes = (text) => new TextEncoder().encode(text.replaceAll("|", BETWEEN));
          const read = (text) => unpack(bytes(text), "Q1AA"), good = "0a1b2c3d|M|||7|1798799400|";
          const odd = read("0a1b2c3d|Z9|x|Q2BB|7|99999999999||a\\u202eb\\u0007|<b>x");
          const passed = new TextDecoder().decode(pack(odd)).replaceAll(BETWEEN, "|");
          return ["", "0a1b2c3d", "0a1b2c3|M|||7|1|", "0a1b2c3d|m|||7|1|", "0a1b2c3d|M|y||7|1|",
              "0a1b2c3d|M||q1|7|1|", "0a1b2c3d|M|||-7|1|", "0a1b2c3d|M|||7|now|",
              "0a1b2c3d|M|||7|1|zz", "0a1b2c3d|M|||7|1|5be1070a",
              good + "|".repeat(41)].every((x) => read(x) === null)
            && unpack(new Uint8Array([255]), "Q1AA") === null
            && odd.exercise && odd.origin === "Q2BB" && odd.values[0] === "ab"
            && shown(odd)[1].join() === "2,<b>x" && timeText(odd.written)
            && passed === "0a1b2c3d|Z9|x|Q2BB|7|99999999999||ab|<b>x"
            && read(good + "|constructor").origin === "Q1AA"
            && shown(read(good + "|constructor"))[0][1] === "constructor";
        }""")
        # The browser lets an app take a file from the computer by its own field.
        chosen = frame.evaluate_handle("""() => {
          const input = document.createElement("input");
          input.type = "file";
          document.body.prepend(input);
          return input;
        }""")
        with b.expect_file_chooser() as chooser:
            chosen.as_element().click()
        chooser.value.set_files(
            {"name": "x.txt", "mimeType": "text/plain", "buffer": b"from the computer"}
        )
        read = "async (input) => await input.files[0].text()"
        assert chosen.evaluate(read) == "from the computer"
        browser.close()
    assert errors == []


@pytest.mark.timeout(700)
def test_a_file_goes_between_two_stations(demo: Any) -> None:
    """In pieces, in a transfer that the operator approves (decision 0177); stopped, it goes on
    from the pieces that are there."""
    port, _ = demo
    errors: list[str] = []
    sent = random.Random(7).randbytes(2_400)
    checks = (APPS / "files.js").read_text(encoding="utf-8")
    with sync_api.sync_playwright() as p:
        browser = launch(p)
        a, b = browser.new_page(), browser.new_page()
        for page, at in ((a, port), (b, port + 1)):
            page.on("pageerror", lambda e: errors.append(str(e)))
            sign_in(page, at)
            page.click("#appstab")
            row = page.locator("#applist li", has_text="File Transfer")  # it comes with the gateway
            row.locator("input:checked").wait_for(timeout=10_000)
            row.get_by_role("button", name="Open").click()
        here, there = (page.frame_locator("#appframe iframe") for page in (a, b))
        here.locator("#none", has_text="No files yet.").wait_for(timeout=10_000)
        frame = next(f for f in a.frames if "/apps/" in f.url)
        frame.evaluate("PIECES.splice(0, 2, 494)")  # short ones: the demo is as slow as HF
        file = {"name": "a\u202eb.bin", "mimeType": "application/octet-stream", "buffer": sent}
        here.locator("#file").set_input_files(file)
        here.locator("#cost", has_text="1. Connect with the station").wait_for(timeout=10_000)
        assert here.locator("#name").inner_text() == "a_b.bin"
        a.click("#applink")
        a.fill("#appconnectpeer", "demo2")
        a.click("#appconnectform button")
        a.locator("#applink.up", has_text="DEMO2").wait_for(timeout=90_000)

        # On a calling frequency there is no Send. The demo has no radio, so the gateway is asked.
        frame = next(f for f in a.frames if "/apps/" in f.url)
        here.locator("#send:enabled").wait_for(timeout=10_000)
        frame.evaluate(checks)
        frame.evaluate("onACallingFrequency()")
        assert "2. Press DEMO2 above" in here.locator("#cost").inner_text()
        assert here.locator("#send").is_disabled()
        frame.evaluate("reckon()")
        here.locator("#cost", has_text="on the air, without repeats").wait_for()
        here.locator("#send:enabled").click()

        there.locator("#files button", has_text="a_b.bin").click(timeout=90_000)
        assert "DEMO1 wants to send you this file." in there.locator("#state").inner_text()
        there.locator("#accept:enabled").click()
        asked = a.locator("#appasktext", has_text="File Transfer asks to transmit for about")
        asked.wait_for(timeout=90_000)
        assert "does not know the frequency" in asked.inner_text()
        a.click("#appaskyes")
        here.locator("#state", has_text="1 of 5 pieces are there").wait_for(timeout=180_000)
        left = re.compile(r"About \d+ min left, until \d\d:\d\d\. SNR -?\d+ dB, about \d")
        here.locator("#cost", has_text=left).wait_for(timeout=30_000)
        here.locator("#stop").click()
        here.locator("#state", has_text="Send goes on from here").wait_for(timeout=10_000)

        # Both apps were closed: it goes on from there, and nobody accepts it again.
        for page in (a, b):
            page.click("#appclose")
            row = page.locator("#applist li", has_text="File Transfer")
            row.get_by_role("button", name="Open").click()
        here.locator("#files button", has_text="a_b.bin").click(timeout=10_000)
        here.locator("#send:enabled").click(timeout=10_000)
        a.click("#appaskyes", timeout=90_000)
        there.locator("#files button", has_text="Receiving").click(timeout=90_000)
        there.locator("#cost", has_text=left).wait_for(timeout=180_000)
        here.locator("#state", has_text="It arrived whole.").wait_for(timeout=240_000)
        there.locator("#back").click()
        there.locator("#files button", has_text="Received whole.").click(timeout=10_000)
        there.locator("#save").click()
        with b.expect_download() as download:
            b.click("#appaskyes")
        assert download.value.suggested_filename == "a_b.bin"
        assert Path(download.value.path()).read_bytes() == sent
        there.locator("#delete").click()
        there.locator("#delete", has_text="Really delete").click()
        there.locator("#none").wait_for()
        frame = next(f for f in b.frames if "/apps/" in f.url)
        assert frame.evaluate("ask('items').then((m) => m.items.length)") == 0

        # What comes is checked; text and pictures are made smaller.
        frame.evaluate(checks)
        assert frame.evaluate("checkWhatComes()") == []
        browser.close()
    assert errors == []
