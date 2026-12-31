# SPDX-License-Identifier: AGPL-3.0-or-later
"""Station setup in a real browser (decision 0094, stage 3).

The first test runs the gateway's own process without a station file and sets
it up through its web interface against an emulated Kenwood TS-480 through
Hamlib's real rigctld, from the choice of the radio to the running station, in the same
page and with the same token. The emulator's serial port is a pseudo-terminal
without modem lines, so the gateway runs with the emulator's recorded lines in
their place, as the gateway's own process test does; real lines are the
hardware test's.

The others serve setup mode in this process with stand-ins for Hamlib,
discovery, the connection test and start-up, as the endpoint tests use, for
the three ways a radio is found: named by its USB identity, behind a USB serial
adapter, and not found at all.

Needs Playwright and its browser, as test_ui_browser.py says, and Hamlib.
"""

import asyncio
import contextlib
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from pyrsos.gateway.network import own_addresses
from pyrsos.gateway.radio.discovery import Discovery
from pyrsos.gateway.station_setup import STORE_NAME
from pyrsos.gateway.store import Store
from tests.e2e.test_ui_browser import launch, sync_api
from tests.hamlib import needs_hamlib
from tests.radio_emulator import KenwoodRadio

pytestmark = [
    pytest.mark.skipif(sys.platform != "linux", reason="the port owner is Linux only"),
    needs_hamlib,
]

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = (
    "import sys; import pyrsos.gateway.radio.port as port;"
    " from tests.radio_emulator import RecordedLines; port.ModemLines = RecordedLines;"
    " from pyrsos.gateway.__main__ import main; sys.exit(main(sys.argv[1:]))"
)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def another_device_comes_in(browser: Any, page: Any) -> None:
    """The operator opens the gateway to the local network, without a certificate, and
    another device signs in there (decision 0146)."""
    page.click("#statusbutton")
    page.locator("#status[open]").wait_for(timeout=10_000)
    page.click("#statusadvanced summary")
    page.click("#devicestab")
    page.check("#network")
    page.locator("#networktext", has_text="On the other device open http://").wait_for(
        timeout=20_000
    )
    address = page.inner_text("#networktext").split(" open ")[1].split(",")[0]
    page.fill("#devicename", "phone")
    page.click("#deviceform button")
    page.locator("#devicetoken").wait_for(timeout=10_000)
    device = browser.new_context().new_page()
    device.goto(address)
    device.locator("#login").wait_for(timeout=10_000)  # not this computer, by its address
    device.fill("#token", page.inner_text("#devicetokenvalue"))
    device.click("#loginform button")
    device.locator("#stream.ok").wait_for(state="attached", timeout=10_000)
    # What a browser keeps for https is not needed for a message's key.
    assert device.evaluate("!window.isSecureContext && newKey() !== newKey()")
    page.uncheck("#network")
    page.locator("#networktext", has_text="this computer only").wait_for(timeout=20_000)
    device.locator("#stream", has_text="Reconnecting").wait_for(timeout=10_000)
    page.click("#statusclose")


def test_a_station_is_set_up_in_the_browser_and_runs(tmp_path: Path) -> None:
    port = free_port()
    path = tmp_path / "station" / "station.toml"
    errors: list[str] = []
    # A radio set to 38400 bps; its profile names 115200: the gateway finds it.
    with KenwoodRadio(rate=38400) as radio:
        gateway = subprocess.Popen(
            [sys.executable, "-c", LAUNCHER, str(path), "--port", str(port)],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
        )
        try:
            with sync_api.sync_playwright() as p:
                browser = launch(p)
                page: Any = browser.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                for _ in range(100):  # the server may still be starting
                    try:
                        page.goto(f"http://127.0.0.1:{port}/")
                        break
                    except sync_api.Error:
                        page.wait_for_timeout(200)
                # On this computer setup asks for no code and no token (decision 0163).
                page.locator("#setup").wait_for(timeout=10_000)
                # The gateway's own page, not the demo's application.
                assert page.inner_text("#brandname") == "Pyrsos gateway setup"
                assert page.inner_text("#foot") == "Experimental: on the air for testing only."

                # A pseudo-terminal is not found on USB: "My radio isn't listed",
                # its path typed in, and which radio it is.
                page.click("#notlisted")
                page.select_option("#port", "")
                page.fill("#device", radio.path)
                page.fill("#searchtext", "kenwood ts-480")
                ts480 = page.locator("#found option", has_text="TS-480").first
                ts480.wait_for(state="attached", timeout=10_000)
                page.select_option("#found", label=ts480.inner_text())
                page.fill("#callsign", "sv1teu")
                page.fill("#setuplocator", "kn10")

                # Nothing opens the port before the statement: an interface's
                # lines may key the radio, whatever its PTT method.
                statement = page.locator("#statements input[data-key=load_connected]")
                statement.wait_for(timeout=10_000)
                page.click("#setupbutton")
                page.locator("#setuperror", has_text="Tick the statement").wait_for(timeout=10_000)
                assert page.locator("#progress li").count() == 0

                # The gateway chooses the PTT method; this station keys on RTS.
                assert page.is_hidden("#ptt")
                page.click("#advancedtoggle")
                page.select_option("#ptt", "rts")
                statement.wait_for(timeout=10_000)
                statement.check()

                # The PTT test, under Advanced: a dummy load, and the frequency the
                # radio is on, read by a connection test that finds the CAT rate.
                page.check("#dummyload")
                page.fill("#seconds", "1")
                page.click("#readfrequency")
                page.locator("#frequencytext", has_text="14.074000 MHz").wait_for(timeout=120_000)
                page.locator("#file", has_text="serial_speed = 38400").wait_for(timeout=10_000)
                page.check("#frequencyok")
                page.click("#pttbutton")
                page.locator(
                    "#pttresult li.ok", has_text="PTT released and read back released"
                ).wait_for(timeout=60_000)

                # The file shown is the file the save writes, with the port setup
                # runs on and the rate the gateway found.
                shown = page.inner_text("#file")
                assert f"port = {port}" in shown and 'ptt = "rts"' in shown
                assert 'callsign = "SV1TEU"' in shown

                # One button: the radio tested, the file written, the station
                # started; then the same page is the station's.
                page.click("#setupbutton")
                page.locator("#goon").wait_for(timeout=120_000)
                # What setup did stays readable until the operator goes on.
                assert "Station running" in page.inner_text("#progress")
                assert page.is_hidden("#app") and page.is_hidden("#setupbutton")
                page.click("#goon")
                page.locator("#app").wait_for(timeout=10_000)
                page.locator("#call", has_text="SV1TEU").wait_for(timeout=10_000)
                page.locator("#transmit", has_text="Transmit ready").wait_for(timeout=10_000)
                assert page.inner_text("#brandname") == "Pyrsos gateway"
                assert page.title() == "Pyrsos gateway · SV1TEU"
                assert page.locator("#helpdemo").is_hidden()
                page.click("#statusbutton")
                page.locator("#status[open]").wait_for(timeout=10_000)
                status = page.inner_text("#statuslist")
                for line in (
                    "Kenwood TS-480 (unverified profile)",
                    "38400 bps",
                    "PTT\nRTS",
                    "None yet: no messages over the radio",
                ):
                    assert line in status, status
                page.click("#statusclose")
                page.click("#statusbutton")
                page.locator("#status[open]").wait_for(timeout=10_000)
                assert page.is_hidden("#statusactions")  # nothing to recover
                page.click("#statusclose")
                # Stop, then the operator's recovery (decision 0096). The event
                # stream is shut first: the page shows what the answers say.
                page.evaluate("state.socket.onclose = null; state.socket.close()")
                # Status opens by itself with Recover in view, also on a phone, where
                # its rows alone fill the screen.
                page.set_viewport_size({"width": 360, "height": 400})
                page.click("#stopbutton")
                page.locator("#status[open]").wait_for(timeout=10_000)
                page.locator("#transmit", has_text="Stopped: see Status").wait_for(timeout=10_000)
                sync_api.expect(page.locator("#recoverbutton")).to_be_in_viewport(ratio=1)
                shown_now = page.inner_text("#statuslist") + page.inner_text("#transmit")
                assert "Transmit\nStopped: nothing is sent" in shown_now
                assert "emergency_stop" not in shown_now
                page.set_viewport_size({"width": 1280, "height": 720})
                page.click("#recoverbutton")
                page.locator("#statusresult", has_text="Recovered").wait_for(timeout=30_000)
                page.locator("#transmit", has_text="Transmit ready").wait_for(timeout=10_000)
                assert page.is_hidden("#statusactions")
                # It looks for a newer version, and works whether it gets an answer or not.
                page.locator("#newerbutton").wait_for(timeout=30_000)
                assert page.is_checked("#newerdaily")
                page.click("#statusclose")
                # No modem yet: the page says so, and offers no session or message
                # to send, rather than an error when one is tried.
                page.locator("#nomodem", has_text="No modem yet").wait_for(timeout=10_000)
                for offered in ("#newmsg", "#compose", "#connectform", "#start", "#nopeers"):
                    assert page.is_hidden(offered), offered
                assert page.is_hidden("#nostations")  # nothing can be heard yet, and why
                assert page.is_visible("#nostationsmodem")
                assert page.is_hidden("#setup")
                assert "pyr_" not in str(page.context.storage_state())
                if own_addresses():
                    another_device_comes_in(browser, page)
                browser.close()
            saved = path.read_text(encoding="utf-8")
            assert saved.strip() == shown.strip()
            gateway.send_signal(signal.SIGTERM)
            assert gateway.wait(15) == 0
            with Store(path.parent / STORE_NAME) as store:
                assert store.locator() == "KN10"
        finally:
            if gateway.poll() is None:
                gateway.kill()
                gateway.wait()
    assert errors == []


# ------------------------------------------------- the three ways a radio is found


@contextlib.contextmanager
def served(
    tmp_path: Path, find_devices: Callable[[], Discovery], tester: Any = None
) -> Iterator[Any]:
    """Setup mode in this process with stand-ins, and a page signed in to it."""
    import uvicorn

    from pyrsos.gateway.api.setup_mode import SetupMode, create_setup_app
    from pyrsos.gateway.radio.profiles import load_profiles
    from pyrsos.gateway.store import Store
    from tests.unit.gateway.test_setup import Tester, hamlib
    from tests.unit.gateway.test_setup_endpoints import Started

    port = free_port()
    with Store(tmp_path / "gateway.sqlite3") as store:
        setup = SetupMode(
            store,
            port,
            hamlib=hamlib(),
            profiles=load_profiles(),
            find_devices=find_devices,
            tester=tester or Tester(),
            modem_missing=lambda: None,
            station_file=tmp_path / "station.toml",
            start=Started(),
        )
        server = uvicorn.Server(
            uvicorn.Config(
                create_setup_app(setup), host="127.0.0.1", port=port, log_level="warning"
            )
        )
        thread = threading.Thread(target=lambda: asyncio.run(server.serve()), daemon=True)
        thread.start()
        while not server.started:
            time.sleep(0.05)
        errors: list[str] = []
        try:
            with sync_api.sync_playwright() as p:
                browser = launch(p)
                page: Any = browser.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{port}/")
                page.locator("#setup").wait_for(timeout=10_000)
                yield page
                browser.close()
        finally:
            server.should_exit = True
            thread.join(10)
        assert errors == []


def test_setup_from_an_icon_can_be_ended_on_the_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pyrsos.gateway import ending
    from tests.unit.gateway.test_setup import found

    ended: list[bool] = []
    monkeypatch.setattr(ending, "end_soon", lambda: ended.append(True))
    with served(tmp_path, found) as page:
        assert page.is_hidden("#setupend")
        ending.page_may_end()
        page.reload()
        page.click("#setupend")
        page.locator("#ended").wait_for(timeout=10_000)
        assert page.is_hidden("#setup") and ended == [True]
    monkeypatch.setattr(ending, "_from_the_page", False)


def test_setup_does_not_open_for_another_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pyrsos.gateway.api import local
    from tests.unit.gateway.test_setup import found

    with served(tmp_path, found) as page:
        monkeypatch.setattr(local, "of_this_user", lambda caller, port: False)
        page.reload()
        page.locator("#nothere").wait_for(timeout=10_000)
        assert page.is_hidden("#setup") and page.is_hidden("#login")


def test_one_radio_found_is_chosen_and_set_up_with_one_button(tmp_path: Path) -> None:
    # An IC-7300 alone: chosen already, its sound card the one its profile names,
    # PTT and rate from its profile. The operator gives the callsign and the
    # statement its RTS keying needs, and presses Set up.
    from tests.unit.gateway.test_setup import IC7300, IC7300_PORT, found

    def one() -> Discovery:
        everything = found()
        return Discovery(
            (IC7300_PORT,),
            everything.audio,
            tuple(r for r in everything.radios if r.usb == IC7300),
        )

    with served(tmp_path, one) as page:
        page.locator("#radio option").first.wait_for(state="attached", timeout=10_000)
        assert page.input_value("#radio") == IC7300.path
        page.fill("#callsign", "sv1teu")
        page.locator("#statements input[data-key=load_connected]").check(timeout=10_000)
        page.click("#setupbutton")
        page.locator("#progress li.ok", has_text="Station saved").wait_for(timeout=10_000)
        assert page.locator("#progress li").all_inner_texts()[:4] == [
            "Radio answers on CAT (115200 bps)",
            "PTT method selected (RTS)",
            "Matching USB audio device found (USB Audio CODEC)",
            f"Station saved ({tmp_path / 'station.toml'})",
        ]
        assert page.is_hidden("#setupbutton")  # the checklist in its place
        assert page.is_hidden("#advanced[open]")  # nothing else was opened
    saved = (tmp_path / "station.toml").read_text(encoding="utf-8")
    assert 'model = "icom-ic7300"' in saved and 'name = "CODEC"' in saved
    assert '[modem]\nkind = "datac"' in saved  # decision 0132


def test_found_radios_and_an_adapter_are_set_up_with_one_button(tmp_path: Path) -> None:
    # The project page's concept: choose the radio, enter the callsign, press one
    # button. An IC-7300, named by its USB identity, and a Digirig, a USB serial
    # adapter that cannot say which radio is behind it.
    from tests.unit.gateway.test_setup import found

    with served(tmp_path, found) as page:
        radios = page.locator("#radio option")
        radios.first.wait_for(state="attached", timeout=10_000)
        assert radios.all_inner_texts() == [
            "Icom IC-7300 (USB 1-2.1, /dev/ttyUSB0)",
            "CP2102 USB to UART Bridge (USB 1-3.1, /dev/ttyUSB1)",
        ]
        assert page.input_value("#radio") == "1-2.1"  # the first is chosen already
        assert page.is_hidden("#modelpick") and page.is_hidden("#manual")
        page.fill("#callsign", "sv1teu")

        # The statement only where opening the port can key the radio: the
        # IC-7300 keys on RTS; by CAT on its own USB port, nothing would.
        statements = page.locator("#statements input[data-key]")
        statements.first.wait_for(timeout=10_000)
        assert page.inner_text("#statements").startswith("Antenna or dummy load connected")
        page.click("#advancedtoggle")
        page.select_option("#ptt", "cat")
        statements.first.wait_for(state="detached", timeout=10_000)
        page.click("#advancedtoggle")

        # The adapter: one question, which radio is behind it.
        page.select_option("#radio", "1-3.1")
        page.locator("#modelpick").wait_for(timeout=10_000)
        page.fill("#searchtext", "g90")
        g90 = page.locator("#found option", has_text="G90").first
        g90.wait_for(state="attached", timeout=10_000)
        page.select_option("#found", label=g90.inner_text())
        assert page.input_value("#ptt") == "rts"  # the G90 profile's
        statements.first.wait_for(timeout=10_000)  # an adapter's wiring is unknown
        page.click("#setupbutton")
        page.locator("#setuperror", has_text="Tick the statement").wait_for(timeout=10_000)
        assert page.locator("#progress li").count() == 0
        statements.first.check()
        page.click("#setupbutton")
        page.locator("#progress li.ok", has_text="Station saved").wait_for(timeout=10_000)
        steps = page.locator("#progress li")
        assert steps.all_inner_texts()[:4] == [
            "Radio answers on CAT (19200 bps)",
            "PTT method selected (RTS)",
            "Sound card USB PnP Sound Device shares a USB hub with the radio: check it under"
            " Advanced",
            f"Station saved ({tmp_path / 'station.toml'})",
        ]
        assert [steps.nth(i).get_attribute("class") for i in range(4)] == [
            "ok",
            "ok",
            "warn",
            "ok",
        ]
        shown = page.inner_text("#file")
    saved = (tmp_path / "station.toml").read_text(encoding="utf-8")
    assert saved.strip() == shown.strip()  # what the page showed is what was written
    assert 'model = "xiegu-g90"' in saved and 'callsign = "SV1TEU"' in saved
    assert "serial_speed" not in saved  # found at the profile's rate, which it implies


def test_no_radio_found_offers_a_retry_and_the_way_by_hand(tmp_path: Path) -> None:
    with served(tmp_path, lambda: Discovery((), (), ())) as page:
        page.locator("#noradio", has_text="No radio found").wait_for(timeout=10_000)
        assert page.is_hidden("#radio") and page.is_hidden("#modelpick")
        assert page.is_hidden("#manual") and not page.is_visible("#rate")  # Advanced closed
        page.click("#retry")
        page.locator("#noradio").wait_for(timeout=10_000)
        page.click("#notlisted")
        page.locator("#manual").wait_for(timeout=10_000)
        assert page.is_hidden("#noradio") and page.is_visible("#modelpick")
        assert page.locator("#port option").all_inner_texts() == ["Another device: type its path"]
        assert page.is_visible("#device") and page.inner_text("#radiolabel") == "Serial port"
        page.fill("#callsign", "sv1teu")
        page.click("#setupbutton")
        page.locator("#setuperror", has_text="Choose the serial port").wait_for(timeout=10_000)


def test_a_radio_that_does_not_answer_stops_with_one_hint(tmp_path: Path) -> None:
    from pyrsos.gateway.radio.rigctld import ConnectionReport
    from tests.unit.gateway.test_setup import IC7300_PORT, Tester, found

    silent = Tester(ConnectionReport(False, None, None, None, None, None, ("no answer",)))
    with served(tmp_path, found, silent) as page:
        page.locator("#radio option").first.wait_for(state="attached", timeout=10_000)
        page.fill("#callsign", "sv1teu")
        page.locator("#statements input[data-key=load_connected]").check(timeout=10_000)
        page.click("#setupbutton")
        page.locator("#progress li.bad", has_text="Radio does not answer on CAT").wait_for(
            timeout=10_000
        )
        assert page.inner_text("#setuperror") == (
            f"Check that the Icom IC-7300 is on and its CAT cable is in {IC7300_PORT.id}."
            " The radio's instructions are under Advanced."
        )
        assert page.locator("#progress li").count() == 1  # nothing saved or started
        assert page.is_visible("#setupbutton")  # to try again
    assert not (tmp_path / "station.toml").exists()


def test_the_checklist_ends_with_the_modem_as_it_is(tmp_path: Path) -> None:
    # Decisions 0132 and 0134: each line is said once it is true, and the operator does
    # nothing. The levels need the band he has not chosen. The running station's answers
    # stand in for it.
    from tests.unit.gateway.test_setup import found

    levels: dict[str, Any] = {"open": False, "receive": None, "heard": None}
    levels.update(receive_state="finding", transmit=9, transmit_checked=False)
    asked: list[dict[str, Any]] = []

    def answer(route: Any) -> None:
        asked.append(dict(levels))
        if len(asked) == 2:
            levels.update(open=True, receive=60, receive_state="waiting")
        route.fulfill(json=asked[-1])

    with served(tmp_path, found) as page:
        page.locator("#radio option").first.wait_for(state="attached", timeout=10_000)
        page.route("**/api/v1/levels", answer)
        saved = {"station_file": "station.toml", "started": True}
        page.route("**/api/v1/setup/save", lambda route: route.fulfill(json=saved))
        page.evaluate("untilStation = async () => true; start = async () => {}")
        page.fill("#callsign", "sv1teu")
        page.locator("#statements input[data-key=load_connected]").check(timeout=10_000)
        page.click("#setupbutton")
        page.locator("#progress li.ok", has_text="Modem ready").wait_for(timeout=20_000)
        page.locator("#goon").wait_for(timeout=10_000)
        assert page.locator("#progress li").all_inner_texts()[-4:] == [
            "Station running",
            "Modem ready",
            "The receive level is set once you choose a band",
            "The transmit level starts low: check it under Status",
        ]
        assert page.is_visible("#progress")
        page.click("#goon")
        page.locator("#progress").wait_for(state="hidden", timeout=10_000)
