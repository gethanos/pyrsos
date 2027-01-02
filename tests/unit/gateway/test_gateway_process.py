# SPDX-License-Identifier: AGPL-3.0-or-later
"""The gateway for a real station (T5.8; decision 0089), with Hamlib's real
rigctld against an emulated Kenwood TS-480 through the gateway's own port:
start-up on the real radio, the API of a station without a modem, decision
0085's rule, a radio that does not answer at start-up, and the process itself,
started and stopped by a signal."""

import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from pyrsos.gateway.__main__ import BrokenOff, Running, open_station, serve
from pyrsos.gateway.__main__ import main as gateway_main
from pyrsos.gateway.api.app import create_app
from pyrsos.gateway.api.auth import new_token, token_hash
from pyrsos.gateway.radio.discovery import Discovery
from pyrsos.gateway.radio.hamlib import SerialCaps
from pyrsos.gateway.startup import StartupError
from pyrsos.gateway.txcontrol import DutyCycle, TxDenied, TxPolicy, TxRequest
from tests.hamlib import needs_hamlib
from tests.radio_emulator import TS480, KenwoodRadio, RecordedLines, children, held_here
from tests.unit.gateway.conftest import AT_THE_START

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Windows has a port of its own")

QUICK = {"settle_s": 0.1, "confirm_s": 0.1, "poll_s": 0.05}  # line PTT: no CAT cache


def nothing_found() -> Discovery:
    return Discovery((), (), ())


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def station_file(
    tmp: Path, device: str, ptt: str = "rts", port: int = 8080, extra: str = ""
) -> Path:
    path = tmp / "station.toml"
    path.write_text(
        f"""[station]
callsign = "SV1TEU"

[radio]
kind = "rigctld"
hamlib_model = {TS480}
ptt = "{ptt}"
serial_speed = 38400
serial = {{ id = "{device}" }}

[store]
path = "gateway.sqlite3"

[log]
path = "gateway.log"

[api]
port = {port}
{extra}""",
        encoding="utf-8",
    )
    return path


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def test_the_help_says_what_the_station_file_is(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as done:
        gateway_main(["--help"])
    assert done.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "station_file the station file; where it does not exist yet, setup mode" in text
    assert "(default: station.toml)" in text


@needs_hamlib
def test_start_up_interrupted_after_the_radio_opened_closes_it(tmp_path: Path) -> None:
    # Ctrl-C during start-up's PTT readback, the radio already open: the port is
    # closed and rigctld ended, not left behind with the process stopping.
    async def go(radio: KenwoodRadio) -> None:
        before = held_here(radio.path)
        starting = asyncio.ensure_future(
            open_station(
                station_file(tmp_path, radio.path),
                find_devices=nothing_found,
                to_stderr=False,
                lines=RecordedLines(),
                **(QUICK | {"settle_s": 5.0}),  # the readback waits: time to interrupt it
            )
        )
        for _ in range(250):
            await asyncio.sleep(0.02)
            if children("rigctld") and held_here(radio.path) > before:
                break
        await asyncio.sleep(0.5)  # past the health read, in the readback
        assert children("rigctld")
        starting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await starting
        assert held_here(radio.path) == before
        assert not children("rigctld")

    with KenwoodRadio() as radio:
        run(go(radio))


@needs_hamlib
def test_a_modem_that_cannot_start_closes_the_radio_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Its codec2 library is missing (decision 0119): start-up fails with the radio open.
    pytest.importorskip("numpy")
    monkeypatch.setenv("PYRSOS_CODEC2", str(tmp_path / "missing.so"))
    card = '{ id = "alsa:null" }'
    extra = f'[audio]\ninput = {card}\noutput = {card}\n[modem]\nkind = "datac"\n'

    async def go(radio: KenwoodRadio) -> None:
        before = held_here(radio.path)
        with pytest.raises(StartupError, match="cannot start the modem"):
            await open_station(
                station_file(tmp_path, radio.path, extra=extra),
                find_devices=nothing_found,
                to_stderr=False,
                lines=RecordedLines(),
                **QUICK,
            )
        assert held_here(radio.path) == before and not children("rigctld")

    with KenwoodRadio() as radio:
        run(go(radio))


@needs_hamlib
def test_start_up_on_the_real_radio_and_the_api_without_a_modem(tmp_path: Path) -> None:
    async def go(radio: KenwoodRadio) -> None:
        running = await open_station(
            station_file(tmp_path, radio.path),
            find_devices=nothing_found,
            to_stderr=False,
            lines=RecordedLines(),
            **QUICK,
        )
        try:
            assert running.started.inhibited is None  # PTT released and read back released
            controller = running.radio.controller
            assert controller is not None and controller.inhibited is None
            assert running.radio.ptt is not None and running.radio.ptt.healthy
            # Without a tuner the radio side authorizes nothing: no part of the gateway keys it.
            with pytest.raises(TxDenied) as denied:
                await controller.request(TxRequest(1, 14_074_000, (300, 2800), 1_000))
            assert denied.value.reason == "not_authorized"
            token = new_token()
            running.started.store.client_add("op", "operator", token_hash(token), None)
            h = {"Authorization": f"Bearer {token}"}
            http = TestClient(create_app(running.gateway))
            status = http.get("/api/v1/status", headers=h).json()
            assert (status["modem"], status["transmit"], status["sessions"]) == (False, "ok", 0)
            radio_view = http.get("/api/v1/radio", headers=h).json()
            assert radio_view["answers"] is True and radio_view["hamlib_model"] == TS480
            for method, url in (("post", "/api/v1/sessions"), ("delete", "/api/v1/sessions/1")):
                r = http.request(method.upper(), url, headers=h, json={"peer": "SV9XYZ"})
                assert (r.status_code, r.json()["detail"]) == (503, "no_modem_configured")
            sent = http.post(
                "/api/v1/messages",
                headers={**h, "Idempotency-Key": "k1"},
                json={"to": "SV9XYZ", "text": "hello"},
            )
            assert (sent.status_code, sent.json()["detail"]) == (503, "no_modem_configured")
            history = http.get("/api/v1/messages", headers=h).json()
            assert history["outbox"] == [] and history["inbox"] == []  # nothing was queued
            assert http.get("/api/v1/stations", headers=h).json() == []
            assert http.get("/api/v1/sessions", headers=h).json() == []
        finally:
            await running.close()
        assert "TX" not in radio.heard

    with KenwoodRadio() as radio:
        run(go(radio))


@needs_hamlib
def test_a_tune_asked_through_the_api_on_the_real_radio(tmp_path: Path) -> None:
    # Decisions 0090 and 0134: without a word in the station file, the operator's
    # request starts the radio's tuner on the frequency it names, whatever an older
    # station file still lists (decision 0119); the radio ends
    # its tune and the events say so. The API is served on the gateway's loop.
    import httpx2

    tuner = "[tuner]\nbands = [[14000000, 14350000]]\n"

    async def go(radio: KenwoodRadio) -> None:
        running = await open_station(
            station_file(tmp_path, radio.path, extra=tuner),
            find_devices=nothing_found,
            to_stderr=False,
            lines=RecordedLines(),
        )  # the readback's own timing, past the Kenwood backend's PTT cache
        try:
            token = new_token()
            running.started.store.client_add("op", "operator", token_hash(token), None)
            h = {"Authorization": f"Bearer {token}"}
            transport = httpx2.ASGITransport(app=create_app(running.gateway))
            async with httpx2.AsyncClient(transport=transport, base_url="http://gw") as http:
                assert (await http.get("/api/v1/radio", headers=h)).json()["tuner"] == "builtin"
                radio.tune_s = 1.5
                r = await http.post(
                    "/api/v1/radio/tune", headers=h, json={"frequency_hz": 7_100_000}
                )
                assert r.status_code == 202
            events = running.gateway.events
            for _ in range(250):
                if any(e.type == "radio.tune_completed" for e in events.kept):
                    break
                await asyncio.sleep(0.02)
            tunes = [e.type for e in events.kept if e.type.startswith("radio.tune")]
            assert tunes == ["radio.tune_started", "radio.tune_completed"]
            assert radio.tunes == 1 and radio.frequency == "00007100000"
        finally:
            await running.close()
        log = (tmp_path / "gateway.log").read_text(encoding="utf-8")
        assert log.count("tuner.bands has no effect any more") == 1
        assert "tune started on 7100000 Hz" in log
        assert "tune completed on 7100000 Hz after " in log

    with KenwoodRadio() as radio:
        run(go(radio))


def test_a_builtin_tuner_hamlib_cannot_start_stops_start_up(tmp_path: Path) -> None:
    # Decision 0090: refused before the radio's port is opened, naming why.
    class NoTune:
        def caps(self, number: int) -> SerialCaps:
            return SerialCaps(True, 4800, 38400, False, tune=False)

    tuner = '[tuner]\nkind = "builtin"\n'
    with pytest.raises(StartupError, match="offers no TUNE operation"):
        run(
            open_station(
                station_file(tmp_path, "/dev/null-radio", extra=tuner),
                hamlib=NoTune(),  # type: ignore[arg-type]
                find_devices=nothing_found,
                to_stderr=False,
            )
        )


def test_a_port_that_may_belong_to_an_rts_keying_interface_is_not_opened(tmp_path: Path) -> None:
    there = tmp_path / "radio"
    there.touch()

    class Handshake:
        def caps(self, number: int) -> SerialCaps:
            return SerialCaps(True, 4800, 38400, True)

    with pytest.raises(StartupError, match="rts_keys_transmitter = false"):
        run(
            open_station(
                station_file(tmp_path, str(there)),
                hamlib=Handshake(),  # type: ignore[arg-type]
                find_devices=nothing_found,
                to_stderr=False,
            )
        )


@needs_hamlib
def test_a_system_that_is_not_tested_asks_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Decision 0182: macOS. Nothing is keyed before an operator allows it on the page, and
    # his answer outlives the gateway.
    from pyrsos.gateway import station_setup

    monkeypatch.setattr(station_setup, "UNTESTED", True)
    request = TxRequest(1, 14_074_000, (500, 2_500), 500)
    token = new_token()

    async def go(radio: KenwoodRadio, asks: bool) -> None:
        running = await open_station(
            station_file(tmp_path, radio.path, "cat"),
            find_devices=nothing_found,
            to_stderr=False,
            lines=RecordedLines(),
        )
        try:
            controller = running.radio.controller
            assert controller is not None and controller.inhibited is None
            controller.policy = TxPolicy(frozenset({1}), {1: None}, DutyCycle(10_000, 1.0))
            http = TestClient(create_app(running.gateway))
            if asks:
                running.started.store.client_add("op", "operator", token_hash(token), None)
                with pytest.raises(TxDenied, match="not_confirmed"):
                    await controller.request(request)
            operator = {"Authorization": f"Bearer {token}"}
            status = http.get("/api/v1/status", headers=operator).json()
            assert status["transmit"] == ("not_confirmed" if asks else "ok")
            http.post("/api/v1/radio/confirm-untested", headers=operator)
            async with await controller.request(request):
                assert radio.transmitting
        finally:
            await running.close()

    with KenwoodRadio() as radio:
        run(go(radio, True))
        run(go(radio, False))


@needs_hamlib
@pytest.mark.parametrize("ptt", ["rts", "cat"])
@pytest.mark.parametrize("keyed", [False, True])
def test_a_station_starts_without_its_radio_and_finds_it_later(
    tmp_path: Path, ptt: str, keyed: bool
) -> None:
    # Decision 0180. The page is there; nothing may transmit until the radio is there, answers
    # and reads back released. One that comes back keyed is released and held for the operator.
    link = tmp_path / "usb-radio"

    async def go(radio: KenwoodRadio) -> None:
        running = await open_station(
            station_file(tmp_path, str(link), ptt),
            find_devices=nothing_found,
            to_stderr=False,
            lines=RecordedLines(),
            interval_s=0.05,
            first_pause_s=0.05,
            max_pause_s=0.1,
            **QUICK,
        )
        station, controller = running.radio, running.radio.controller
        assert controller is not None and station.ptt is not None
        controller.policy = TxPolicy(frozenset({1}), {1: None}, DutyCycle(10_000, 1.0))
        store = running.started.store
        token = new_token()
        store.client_add("op", "operator", token_hash(token), None)
        manager = asyncio.create_task(station.run())
        try:
            http = TestClient(create_app(running.gateway))
            status = http.get("/api/v1/status", headers={"Authorization": f"Bearer {token}"})
            assert status.status_code == 200 and status.json()["transmit"] == "radio_absent"
            while station.reopens < 3:
                await asyncio.sleep(0.02)
            assert controller.inhibited == "radio_absent" and not radio.heard
            with pytest.raises(TxDenied, match="inhibited"):
                await controller.request(TxRequest(1, 14_074_000, (500, 2_500), 500))
            assert await controller.recover() == "radio_unhealthy"
            assert controller.inhibited == "radio_absent"
            assert [*running.started.faults.active] == ["radio"]

            radio.transmitting = radio.stuck = keyed
            link.symlink_to(radio.path)
            wanted = "ptt_stuck" if keyed else None
            async with asyncio.timeout(20):
                while controller.inhibited != wanted:
                    await asyncio.sleep(0.02)
            assert station.frequency_hz == 14_074_000 and "TX" not in radio.heard
            told = [e.data for e in running.gateway.events.kept if e.type == "radio.transmit"]
            assert told[-1] == {"state": wanted or "ok"}
            assert ("radio" in running.started.faults.active) is keyed
            if not keyed:  # unplugged again, it is not connected again
                link.unlink()
                station._port_lost("the cable was pulled")
                async with asyncio.timeout(20):
                    while controller.inhibited != "radio_absent":
                        await asyncio.sleep(0.02)
        finally:
            manager.cancel()
            await asyncio.gather(manager, return_exceptions=True)
            await running.close()
        assert not children("rigctld")

    with KenwoodRadio() as radio:
        run(go(radio))


@needs_hamlib
def test_a_radio_that_comes_later_is_opened_only_if_its_port_may_be(tmp_path: Path) -> None:
    # Decision 0085's rule needs to see the port: it is asked once the port is there.
    class Handshake:
        def caps(self, number: int) -> SerialCaps:
            return SerialCaps(True, 4800, 38400, True)

    link = tmp_path / "usb-radio"

    async def go(radio: KenwoodRadio) -> None:
        running = await open_station(
            station_file(tmp_path, str(link)),
            hamlib=Handshake(),  # type: ignore[arg-type]
            find_devices=nothing_found,
            to_stderr=False,
            lines=RecordedLines(),
            first_pause_s=0.05,
            max_pause_s=0.05,
            **QUICK,
        )
        controller = running.radio.controller
        assert controller is not None and controller.inhibited == "radio_absent"
        manager = asyncio.create_task(running.radio.run())
        try:
            before = held_here(radio.path)
            link.symlink_to(radio.path)
            async with asyncio.timeout(10):
                while controller.inhibited != "radio_fault":
                    await asyncio.sleep(0.02)
            await asyncio.sleep(0.3)
            assert running.radio.owned is None and held_here(radio.path) == before
            assert not radio.heard
        finally:
            manager.cancel()
            await asyncio.gather(manager, return_exceptions=True)
            await running.close()

    with KenwoodRadio() as radio:
        run(go(radio))


@needs_hamlib
def test_a_radio_that_does_not_answer_at_start_up_is_inhibited_then_recovered(
    tmp_path: Path,
) -> None:
    # Start-up's step 6: the gateway stays up with transmission inhibited; once
    # the radio answers, the connection manager lifts it after the readback.
    class Silent(KenwoodRadio):
        quiet = True

        def _answer(self, command: str) -> str | None:
            if self.quiet and command.startswith("FA"):
                return None  # no answer to the health read
            return super()._answer(command)

    async def go(radio: Silent) -> None:
        running = await open_station(
            station_file(tmp_path, radio.path),
            find_devices=nothing_found,
            to_stderr=False,
            lines=RecordedLines(),
            interval_s=0.1,
            first_pause_s=0.05,
            **QUICK,
        )
        controller = running.radio.controller
        assert controller is not None
        manager = asyncio.create_task(running.radio.run())
        try:
            assert running.started.inhibited == "radio_check"
            assert controller.inhibited == "radio_check"
            assert "radio" in running.started.faults.active
            radio.quiet = False
            for _ in range(400):
                if controller.inhibited is None:
                    break
                await asyncio.sleep(0.05)
            assert controller.inhibited is None
            # The page hears of it (its header showed the block for ever).
            told = [e.data for e in running.gateway.events.kept if e.type == "radio.transmit"]
            assert told[-1] == {"state": "ok"}
            assert "radio" not in running.started.faults.active
        finally:
            manager.cancel()
            await asyncio.gather(manager, return_exceptions=True)
            await running.close()

    with Silent() as radio:
        run(go(radio))


@needs_hamlib
def test_the_gateway_process_serves_and_stops_on_a_signal(tmp_path: Path) -> None:
    port = free_port()
    with KenwoodRadio() as radio:
        path = station_file(tmp_path, radio.path, port=port)
        token = subprocess.run(
            [sys.executable, "-m", "pyrsos.gateway.tokens", str(path), "add", "op", "operator"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        env = {**os.environ, "PYTHONUNBUFFERED": "1"}
        # The gateway's own main, with the emulator's recorded lines in place of the
        # modem lines a pseudo-terminal does not have; real lines are the hardware
        # test's (TESTING.md).
        launcher = (
            "import sys; import pyrsos.gateway.radio.port as port;"
            " from tests.radio_emulator import RecordedLines; port.ModemLines = RecordedLines;"
            " from pyrsos.gateway.__main__ import main; sys.exit(main(sys.argv[1:]))"
        )
        gateway = subprocess.Popen(
            [sys.executable, "-c", launcher, str(path)],
            cwd=Path(__file__).resolve().parents[3],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
        )
        try:
            status = None
            for _ in range(150):  # up to about 30 s for start-up and the server
                if status is not None:
                    break
                request = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/v1/status",
                    headers={"Authorization": f"Bearer {token}"},
                )
                try:
                    with urllib.request.urlopen(request, timeout=2) as answer:
                        status = json.loads(answer.read())
                except (urllib.error.URLError, ConnectionError):
                    assert gateway.poll() is None, gateway.stdout.read() if gateway.stdout else ""
                    time.sleep(0.2)
            assert status is not None and status["modem"] is False
            assert status["transmit"] == AT_THE_START  # PTT read back released at start-up
            gateway.send_signal(signal.SIGTERM)
            assert gateway.wait(15) == 0
        finally:
            if gateway.poll() is None:
                gateway.kill()
                gateway.wait()
        log = (tmp_path / "gateway.log").read_text(encoding="utf-8")
        assert "PTT released and verified; the radio answers" in log
        assert "the radio's port is closed" in log
        assert "TX" not in radio.heard


def request_json(
    port: int, path: str, body: dict[str, Any] | None = None, token: str | None = None
) -> Any:
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=None if body is None else json.dumps(body).encode(),
        headers=headers,
        method="GET" if body is None else "POST",
    )
    with urllib.request.urlopen(request, timeout=30) as answer:
        return json.loads(answer.read())


@needs_hamlib
def test_setup_in_the_browser_saves_and_the_gateway_runs_on_the_same_port(
    tmp_path: Path,
) -> None:
    # Decision 0094, point 6: from setup mode to a running gateway in the same
    # process, on the same port and store. The page asks each for its token.
    port = free_port()
    path = tmp_path / "station" / "station.toml"
    with KenwoodRadio() as radio:
        launcher = (
            "import sys; import pyrsos.gateway.radio.port as port;"
            " from tests.radio_emulator import RecordedLines; port.ModemLines = RecordedLines;"
            " from pyrsos.gateway.__main__ import main; sys.exit(main(sys.argv[1:]))"
        )
        gateway = subprocess.Popen(
            [sys.executable, "-c", launcher, str(path), "--port", str(port)],
            cwd=Path(__file__).resolve().parents[3],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
        )
        try:
            signed_in = None
            for _ in range(150):  # up to about 30 s for the server
                try:
                    signed_in = request_json(port, "/api/v1/local", {})
                    break
                except (urllib.error.URLError, ConnectionError) as e:
                    assert not isinstance(e, urllib.error.HTTPError), e
                    time.sleep(0.2)
            assert signed_in is not None
            token = signed_in["token"]
            choices = {
                "device": radio.path,
                "hamlib_model": TS480,
                "ptt": "rts",
                "serial_speed": 38400,
                "callsign": "SV1TEU",
                "confirmations": {"load_connected": True},
            }
            saved = request_json(port, "/api/v1/setup/save", choices, token)
            assert saved["started"] is True and saved["inhibited"] is None
            assert f"port = {port}" in path.read_text(encoding="utf-8")
            status = None
            for _ in range(150):  # the setup server stops, the gateway's starts
                try:
                    request_json(port, "/api/v1/status", token=token)
                except (urllib.error.URLError, ConnectionError) as e:
                    if isinstance(e, urllib.error.HTTPError) and e.code == 401:  # the gateway
                        token = request_json(port, "/api/v1/local", {})["token"]
                        status = request_json(port, "/api/v1/status", token=token)
                        break
                    time.sleep(0.2)
            assert status is not None and status["modem"] is False
            assert status["transmit"] == AT_THE_START  # PTT read back released at start-up
            gateway.send_signal(signal.SIGTERM)
            assert gateway.wait(15) == 0
        finally:
            if gateway.poll() is None:
                gateway.kill()
                gateway.wait()
        assert "TX" not in radio.heard


@needs_hamlib
def test_a_gateway_whose_radio_side_breaks_off_ends_as_a_whole(tmp_path: Path) -> None:
    # Decision 0156: it used to go on serving its page with nobody watching the radio.
    async def go(radio: KenwoodRadio) -> None:
        running = await open_station(
            station_file(tmp_path, radio.path, port=free_port()),
            find_devices=nothing_found,
            to_stderr=False,
            lines=RecordedLines(),
            **QUICK,
        )

        async def breaks() -> None:
            await asyncio.sleep(0.3)
            raise RuntimeError("a fault of the program")

        running.radio.run = breaks  # type: ignore[method-assign]
        async with asyncio.timeout(20):
            assert await serve(running) == 1
        assert running.radio.owned is None  # the port is closed

    with KenwoodRadio() as radio:
        run(go(radio))
    log = (tmp_path / "gateway.log").read_text(encoding="utf-8")
    assert (
        "the radio's side of the gateway broke off: RuntimeError('a fault of the program')" in log
    )
    assert "Traceback" in log and "the radio's port is closed" in log


def test_a_modem_that_breaks_off_ends_the_radio_side_after_the_transmission() -> None:
    # Decision 0156: a modem that ended was not noticed until the gateway stopped.
    done: list[str] = []

    class Controller:
        idle = False

        def shut_down(self) -> None:
            done.append("shut down")
            asyncio.get_running_loop().call_later(0.05, self.released)

        def released(self) -> None:
            done.append("released")
            self.idle = True

    class Radio:
        controller = Controller()

        async def run(self) -> None:
            try:
                await asyncio.Event().wait()
            finally:
                done.append("radio closed")

    class Modem:
        runtime = SimpleNamespace(start=lambda: None)

        async def run(self) -> None:
            raise RuntimeError("no more sound")

    async def go() -> None:
        running = Running(None, Radio(), None, Modem())  # type: ignore[arg-type]
        with pytest.raises(BrokenOff, match="the modem's side .*no more sound"):
            async with asyncio.timeout(5):
                await running.run()

    run(go())
    assert done == ["shut down", "released", "radio closed"]


@needs_hamlib
def test_the_radio_side_ends_before_the_pages_are_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Decision 0157: a page could hold a transmission's end back for up to three seconds,
    # and Windows gives a program whose window is closed only a few.
    async def go(radio: KenwoodRadio) -> None:
        running = await open_station(
            station_file(tmp_path, radio.path, port=free_port()),
            find_devices=nothing_found,
            to_stderr=False,
            lines=RecordedLines(),
            **QUICK,
        )

        async def a_page_that_stays(app: Any, api: Any, ends: Any, sockets: Any = None) -> None:
            for one in sockets or ():
                one.close()
            ends[0].set()  # the operator ends the gateway
            async with asyncio.timeout(5):
                while running.radio.owned is not None:
                    await asyncio.sleep(0.02)

        monkeypatch.setattr("pyrsos.gateway.__main__.serve_app", a_page_that_stays)
        assert await serve(running) == 0

    with KenwoodRadio() as radio:
        run(go(radio))
