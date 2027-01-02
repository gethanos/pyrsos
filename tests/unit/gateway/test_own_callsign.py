# SPDX-License-Identifier: AGPL-3.0-or-later
"""The station's callsign with a prefix and a suffix (decision 0175)."""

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
from typing import Any

import pytest

from pyrsos.gateway.callsign import OwnCallsign, parts
from pyrsos.gateway.station_setup import InvalidChoice
from pyrsos.gateway.store import Store
from tests.hamlib import needs_hamlib
from tests.radio_emulator import TS480, KenwoodRadio
from tests.unit.gateway.conftest import AT_THE_START
from tests.unit.gateway.test_api import Api, B


@pytest.fixture
def store(tmp_path: Path):  # type: ignore[no-untyped-def]
    s = Store(tmp_path / "g.sqlite3")
    yield s
    s.close()


@pytest.mark.parametrize(
    ("typed", "found"),
    [
        ("SV1TEU", ("", "SV1TEU", "")),
        ("SV1TEU/P", ("", "SV1TEU", "P")),
        ("DL/SV1TEU", ("DL", "SV1TEU", "")),
        ("DL/SV1TEU/P", ("DL", "SV1TEU", "P")),
        ("VP2E/G4AB", ("VP2E", "G4AB", "")),
        ("G4A/QRP", ("", "G4A", "QRP")),
    ],
)
def test_a_callsign_typed_whole_is_taken_apart(typed: str, found: tuple[str, str, str]) -> None:
    assert parts(typed) == found


def test_the_choice_is_kept_and_goes_with_the_station_files_callsign(store: Store) -> None:
    own = OwnCallsign("SV1TEU", store)
    assert own.in_use == "SV1TEU" and not own.changed.is_set()
    own.choose("", "")  # as it is: nothing starts anew
    assert store.callsign_parts() is None and not own.changed.is_set()
    own.choose(*own.check("dl/", "/p"))
    assert own.changed.is_set() and own.in_use == "SV1TEU"  # until it has started anew
    assert OwnCallsign("SV1TEU", store).in_use == "DL/SV1TEU/P"
    # The file has a suffix of its own, and the operator takes it off.
    store.set_callsign_parts("", "")
    assert OwnCallsign("SV1TEU/P", store).in_use == "SV1TEU"
    # Another callsign in the file, too long for what was chosen: as the file has it.
    store.set_callsign_parts("SV9", "MM")
    assert OwnCallsign("QD1ABCDEFG", store).in_use == "QD1ABCDEFG"


@pytest.mark.parametrize("chosen", [("ΣΒ9", ""), ("", "P P"), ("A//B", ""), ("SV9XX", "MM")])
def test_what_is_no_callsign_is_refused(store: Store, chosen: tuple[str, str]) -> None:
    with pytest.raises(InvalidChoice):
        OwnCallsign("SV1TEU", store).check(*chosen)


def test_the_operator_chooses_it_with_no_session_open(tmp_path: Path) -> None:
    api, url = Api(tmp_path), "/api/v1/callsign"
    try:
        operator, chosen = api.h("operator"), {"prefix": "DL", "suffix": "P"}
        assert api.http.post(url, headers=operator, json=chosen).status_code == 404  # the demo
        api.gw.own_callsign = own = OwnCallsign("SV1TEU", api.store)
        assert api.http.post(url, headers=api.h("user"), json=chosen).status_code == 403
        wrong = api.http.post(url, headers=operator, json={"prefix": "", "suffix": "Ω"})
        assert (wrong.status_code, wrong.json()["detail"]) == (422, "not_a_callsign")
        opened = api.http.post("/api/v1/sessions", headers=operator, json={"peer": B}).json()
        busy = api.http.post(url, headers=operator, json=chosen)
        assert (busy.status_code, busy.json()["detail"]) == (409, "session_open")
        assert api.store.callsign_parts() is None and not own.changed.is_set()
        api.http.delete(f"/api/v1/sessions/{opened['id']}", headers=operator)
        api.sim.run(until_ms=api.sim.now_ms + 600_000)  # nobody answers its goodbye
        assert api.http.post(url, headers=operator, json=chosen).status_code == 202
        assert api.store.callsign_parts() == ("DL", "P") and own.changed.is_set()
        now = {"callsign": "SV1TEU", "prefix": "", "home": "SV1TEU", "suffix": ""}
        assert api.http.get(url, headers=operator).json() == now  # until it has started anew
    finally:
        api.store.close()


def asked(port: int, path: str, token: str = "", body: Any = None) -> Any:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=5) as answer:
        text = answer.read()
        return json.loads(text) if text else None


def callsign_on(port: int, not_this: str = "") -> tuple[str, str]:
    """The callsign of the station that answers, once it is another one, and a token for it."""
    for _ in range(200):
        try:
            token = asked(port, "/api/v1/local", body={})["token"]
            callsign = asked(port, "/api/v1/status", token)["callsign"]
            if callsign != not_this:
                return callsign, token
        except (urllib.error.URLError, ConnectionError):
            pass
        time.sleep(0.1)
    raise AssertionError("the gateway did not answer in time")


@needs_hamlib
def test_the_station_starts_anew_with_it_on_the_same_radio(tmp_path: Path) -> None:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    launcher = (
        "import sys; import pyrsos.gateway.radio.port as port;"
        " from tests.radio_emulator import RecordedLines; port.ModemLines = RecordedLines;"
        " from pyrsos.gateway.__main__ import main; sys.exit(main(sys.argv[1:]))"
    )
    with KenwoodRadio() as radio:
        path = tmp_path / "station.toml"
        path.write_text(
            f'[station]\ncallsign = "SV1TEU"\n[radio]\nkind = "rigctld"\nhamlib_model = {TS480}\n'
            f'ptt = "rts"\nserial_speed = 38400\nserial = {{ id = "{radio.path}" }}\n'
            f'[store]\npath = "g.sqlite3"\n[log]\npath = "g.log"\n[api]\nport = {port}\n',
            encoding="utf-8",
        )
        gateway = subprocess.Popen(
            [sys.executable, "-c", launcher, str(path)],
            cwd=Path(__file__).resolve().parents[3],
            stdout=subprocess.DEVNULL,
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
        )
        try:
            callsign, token = callsign_on(port)
            assert callsign == "SV1TEU"
            asked(port, "/api/v1/callsign", token, {"prefix": "", "suffix": "p"})
            callsign, token = callsign_on(port, "SV1TEU")
            assert callsign == "SV1TEU/P"
            status = asked(port, "/api/v1/status", token)
            assert status["transmit"] == AT_THE_START  # PTT read back released, as at every start
            assert gateway.poll() is None  # the same process
            gateway.send_signal(signal.SIGTERM)
            assert gateway.wait(15) == 0
        finally:
            if gateway.poll() is None:
                gateway.kill()
                gateway.wait()
        log = (tmp_path / "g.log").read_text(encoding="utf-8")
        assert log.count("PTT released and verified; the radio answers") == 2
        assert log.count("stopped; the radio's port is closed") == 2
        assert "TX" not in radio.heard
