# SPDX-License-Identifier: AGPL-3.0-or-later
"""The setup endpoints of setup mode on the shared setup module (decision 0094,
points 4, 5 and 8), with stand-ins for Hamlib, discovery and both tests."""

import threading
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from pyrsos.gateway.api.auth import token_hash
from pyrsos.gateway.api.setup_mode import SetupMode, create_setup_app
from pyrsos.gateway.config import GatewayConfig
from pyrsos.gateway.radio.profiles import load_profiles
from pyrsos.gateway.radio.rigctld import ConnectionReport, RadioSettings
from pyrsos.gateway.setup import Wizard, parse_args
from pyrsos.gateway.store import Store
from tests.unit.gateway.test_setup import (
    CM108,
    CODEC,
    DIGIRIG,
    DIGIRIG_PORT,
    IC7300,
    IC7300_PORT,
    Operator,
    Tester,
    found,
    hamlib,
)

TOKEN = "pyr_operator-token"


class PttTester:
    __test__ = False

    def __init__(self, released: bool = True) -> None:
        self.released = released
        self.calls: list[dict[str, Any]] = []

    async def __call__(
        self,
        config: GatewayConfig,
        ui: Any,
        seconds: int,
        *args: Any,
        confirm: Any = None,
        **kwargs: Any,
    ) -> bool:
        ui.say("  The radio is on 14.074000 MHz.")
        self.calls.append(
            {
                "config": config,
                "seconds": seconds,
                "load": args[0],
                "confirmed": confirm(14074000, seconds),
            }
        )
        return self.released


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    with Store(tmp_path / "gateway.sqlite3") as s:
        s.client_add("browser", "operator", token_hash(TOKEN), None)
        s.client_add("watcher", "viewer", token_hash("pyr_viewer"), None)
        yield s


def setup_mode(store: Store, **kwargs: Any) -> SetupMode:
    options: dict[str, Any] = {
        "hamlib": hamlib(),
        "profiles": load_profiles(),
        "find_devices": found,
        "tester": Tester(),
        "ptt_tester": PttTester(),
    }
    options.update(kwargs)
    options.setdefault("modem_missing", lambda: None)
    return SetupMode(store, 8080, **options)


def http(setup: SetupMode, token: str | None = TOKEN) -> TestClient:
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return TestClient(
        create_setup_app(setup),
        base_url="http://127.0.0.1:8080",
        client=("127.0.0.1", 5000),
        headers=headers,
    )


IC7300_CHOICES = {
    "usb_path": IC7300.path,
    "device": IC7300_PORT.id,
    "profile": "icom-ic7300",
    "ptt": "rts",
    "audio": CODEC.id,
    "callsign": "sv1teu",
}


def post(c: TestClient, path: str, body: dict[str, Any]) -> Any:
    return c.post(f"/api/v1/setup/{path}", json=body)


# ------------------------------------------------------------------- who may ask


def test_the_setup_endpoints_need_the_operator_token(store: Store) -> None:
    setup = setup_mode(store)
    for token, status in ((None, 401), ("pyr_wrong", 401), ("pyr_viewer", 403)):
        c = http(setup, token)
        assert c.get("/api/v1/setup/radios").status_code == status
        assert post(c, "check", IC7300_CHOICES).status_code == status
    assert http(setup).get("/api/v1/setup/radios").status_code == 200


def test_the_setup_endpoints_pass_the_local_checks_first(store: Store) -> None:
    c = TestClient(
        create_setup_app(setup_mode(store)),
        base_url="http://127.0.0.1:8080",
        client=("192.168.1.9", 5000),
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    r = c.get("/api/v1/setup/radios")
    assert (r.status_code, r.json()) == (403, {"detail": "setup_local_only"})


# ---------------------------------------------------- what setup offers to choose


def test_hamlib_models_and_profiles(store: Store) -> None:
    c = http(setup_mode(store))
    assert c.get("/api/v1/setup/hamlib").json() == {"version": "4.5.5", "models": 4, "unread": 0}
    found_models = c.get("/api/v1/setup/models", params={"q": "xiegu g90"}).json()
    assert found_models["matches"] == 1
    assert found_models["models"] == [
        {"number": 3088, "label": "Xiegu G90", "status": "Stable", "profiles": ["xiegu-g90"]}
    ]
    assert c.get("/api/v1/setup/models").status_code == 422  # a search needs words
    profiles = {p["id"]: p for p in c.get("/api/v1/setup/profiles").json()}
    assert profiles["xiegu-g90"]["state"].startswith("verified by SV1TEU")
    assert "not yet verified" in profiles["icom-ic7300"]["state"]


def test_the_radios_found(store: Store) -> None:
    shown = http(setup_mode(store)).get("/api/v1/setup/radios").json()
    ic7300, digirig = shown["radios"]
    assert ic7300["usb_path"] == IC7300.path and ic7300["profiles"] == ["icom-ic7300"]
    assert ic7300["ports"][0]["id"] == IC7300_PORT.id and ic7300["audio"] == CODEC.id
    # Both cards here are paired through a hub, not on the radio's own USB device.
    assert "shares a USB hub" in ic7300["audio_note"]
    assert digirig["audio"] == CM108.id and "shares a USB hub" in digirig["audio_note"]
    assert {c["id"] for c in shown["cards"]} == {CODEC.id, CM108.id}


def test_hamlib_missing_is_said(store: Store) -> None:
    from tests.unit.gateway.test_setup import broken_hamlib

    c = http(setup_mode(store, hamlib=broken_hamlib()))
    r = c.get("/api/v1/setup/hamlib")
    assert r.status_code == 409 and "was not found" in r.json()["detail"]


# ----------------------------------------------------------- checking the choices


def test_the_browser_and_the_terminal_write_the_same_file(store: Store, tmp_path: Path) -> None:
    # Decision 0094, point 8: the same choices write the same file.
    view = post(http(setup_mode(store)), "check", IC7300_CHOICES).json()
    path = tmp_path / "terminal.toml"
    Wizard(
        Operator(["1", "1", "", "", "", "SV1TEU", "", "y", "n"]),
        hamlib(),
        load_profiles(),
        found,
        Tester(),
        modem_missing=lambda: None,  # as in setup_mode: not what this computer has
    ).run(path, parse_args([str(path)]))
    assert view["file"] == path.read_text(encoding="utf-8")
    assert view["checklist"][0] == "SET > Connectors > DATA MOD: USB"
    assert [x["key"] for x in view["confirmations"]] == ["load_connected"]
    assert view["ptt_testable"]


def test_a_radio_through_an_interface_with_its_notes(store: Store) -> None:
    body = {
        "usb_path": DIGIRIG.path,
        "device": DIGIRIG_PORT.id,
        "profile": "xiegu-g90",
        "ptt": "cat",
        "audio": CM108.id,
        "callsign": "SV1TEU",
    }
    view = post(http(setup_mode(store)), "check", body).json()
    assert any("PTT by CAT" in n for n in view["notes"])
    assert any("shares a USB hub" in n for n in view["notes"])
    assert view["modem"] and '[modem]\nkind = "datac"' in view["file"]  # decision 0132
    lacking = setup_mode(store, modem_missing=lambda: "The modem needs more")
    lacks = post(http(lacking), "check", body).json()
    assert not lacks["modem"] and any("The modem needs more" in n for n in lacks["notes"])
    assert 'model = "xiegu-g90"' in view["file"] and "serial_speed" not in view["file"]


def test_a_hardware_handshake_model_through_an_interface_needs_the_rts_statement(
    store: Store,
) -> None:
    body = {"device": "/dev/ttyUSB3", "hamlib_model": 1035, "ptt": "rts", "callsign": "SV1TEU"}
    view = post(http(setup_mode(store)), "check", body).json()
    assert [x["key"] for x in view["confirmations"]] == ["rts_does_not_key", "load_connected"]
    assert "rts_keys_transmitter" not in view["file"]  # stated only before a test opens the port


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({"profile": "no-such-radio"}, "is not a radio profile"),
        ({"hamlib_model": 3073}, "one of them"),
        ({"profile": None}, "one of them"),
        ({"callsign": "SV1 TEU"}, "Letters, digits"),
        ({"locator": "KN1"}, "not a locator"),
        ({"ptt": "relay"}, "One of"),
        ({"serial_speed": 12345}, "One of"),
        ({"audio": "usb-9-9"}, "no sound card"),
        ({"usb_path": "9-9"}, "no radio or interface"),
        ({"device": DIGIRIG_PORT.id}, "is not a serial port of the radio"),
    ],
)
def test_choices_setup_cannot_take(store: Store, change: dict[str, Any], says: str) -> None:
    r = post(http(setup_mode(store)), "check", {**IC7300_CHOICES, **change})
    assert r.status_code == 422 and says in r.json()["detail"]


def test_bodies_must_be_json_and_nothing_else(store: Store) -> None:
    c = http(setup_mode(store))
    assert c.post("/api/v1/setup/check", data={"device": "x"}).status_code == 415
    assert post(c, "check", {**IC7300_CHOICES, "extra": 1}).status_code == 422


# -------------------------------------------------------------------- the tests


def test_the_connection_test_waits_for_the_confirmations(store: Store) -> None:
    tester = Tester()
    c = http(setup_mode(store, tester=tester))
    r = post(c, "connection-test", IC7300_CHOICES)
    assert r.status_code == 422
    assert r.json()["detail"] == {"error": "confirmations_required", "needed": ["load_connected"]}
    assert tester.settings == []  # the port was not opened
    r = post(c, "connection-test", {**IC7300_CHOICES, "confirmations": {"load_connected": True}})
    assert r.status_code == 200
    assert r.json()["ok"] and r.json()["frequency_hz"] == 7074000
    (s,) = tester.settings
    assert (s.device, s.ptt, s.serial_speed) == (IC7300_PORT.id, "rts", 115200)


def test_a_declined_rts_statement_keeps_the_port_closed(store: Store) -> None:
    tester = Tester()
    c = http(setup_mode(store, tester=tester))
    body = {"device": "/dev/ttyUSB3", "hamlib_model": 1035, "ptt": "rts", "callsign": "SV1TEU"}
    given = {"rts_does_not_key": False, "load_connected": True}
    r = post(c, "connection-test", {**body, "confirmations": given})
    assert r.status_code == 422 and r.json()["detail"]["needed"] == ["rts_does_not_key"]
    assert tester.settings == []


def test_the_gateway_finds_the_cat_rate(store: Store) -> None:
    # Decision 0094: the operator is not asked the CAT rate. The gateway tries
    # the profile's, or Hamlib's, then every rate the model takes, fastest first,
    # and answers the one the radio answered at; a rate given is the only one.
    tester = Tester()
    c = http(setup_mode(store, tester=tester))
    given = {**IC7300_CHOICES, "confirmations": {"load_connected": True}}
    found = post(c, "connection-test", given).json()
    assert tester.rates[0] == [115200, 57600, 38400, 19200, 9600, 4800]
    assert found["ok"] and found["serial_speed"] == 115200
    fixed = post(c, "connection-test", {**given, "serial_speed": 19200}).json()
    assert tester.rates[1] == [] and fixed["serial_speed"] == 19200


def test_a_failed_connection_test_says_what_to_check(store: Store) -> None:
    report = ConnectionReport(False, None, None, None, None, None, ("rigctld did not answer",))
    c = http(setup_mode(store, tester=Tester(report)))
    given = {**IC7300_CHOICES, "confirmations": {"load_connected": True}}
    body = post(c, "connection-test", given).json()
    assert not body["ok"] and body["lines"] == ["rigctld did not answer"]
    assert (
        body["hint"]
        == f"Check that the Icom IC-7300 is on and its CAT cable is in {IC7300_PORT.id}."
    )
    body = post(c, "connection-test", {**given, "serial_speed": 115200}).json()
    assert body["hint"].endswith(", set to 115200 bps.")  # the rate given, not found


def test_a_radio_on_its_own_usb_with_ptt_by_cat_needs_no_statement(store: Store) -> None:
    # Nothing on the radio's own USB port keys it when the port opens, unless PTT
    # is on one of its lines.
    tester = Tester()
    c = http(setup_mode(store, tester=tester))
    by_cat = {**IC7300_CHOICES, "ptt": "cat"}
    assert post(c, "check", by_cat).json()["confirmations"] == []
    assert post(c, "connection-test", by_cat).json()["ok"]
    assert len(tester.settings) == 1


def test_an_interface_needs_the_statement_whatever_the_ptt(store: Store) -> None:
    # The gateway cannot see how an interface is wired: its lines may key the
    # radio when the port opens, even with PTT by CAT. The gateway refuses to
    # open the port, or to save, without the statement, whatever a page showed.
    tester = Tester()
    c = http(setup_mode(store, tester=tester))
    g90 = {
        "usb_path": DIGIRIG.path,
        "device": DIGIRIG_PORT.id,
        "profile": "xiegu-g90",
        "ptt": "cat",
        "callsign": "SV1TEU",
    }
    view = post(c, "check", g90).json()
    assert view["confirmations"] == [
        {
            "key": "load_connected",
            "statement": "Antenna or dummy load connected",
            "why": "The radio may transmit for a moment when the gateway connects to it.",
        }
    ]
    for endpoint in ("connection-test", "save"):
        r = post(c, endpoint, g90)
        assert r.status_code == 422 and r.json()["detail"]["needed"] == ["load_connected"]
    assert tester.settings == []


def test_one_radio_operation_at_a_time(store: Store) -> None:
    started, release = threading.Event(), threading.Event()

    class Slow(Tester):
        async def __call__(
            self, settings: RadioSettings, *, rates: Sequence[int] = ()
        ) -> ConnectionReport:
            import asyncio

            started.set()
            while not release.is_set():
                await asyncio.sleep(0.01)
            return await super().__call__(settings, rates=rates)

    setup = setup_mode(store, tester=Slow())
    body = {**IC7300_CHOICES, "confirmations": {"load_connected": True}}
    answers: list[int] = []
    with http(setup) as c:
        first = threading.Thread(
            target=lambda: answers.append(post(c, "connection-test", body).status_code)
        )
        first.start()
        assert started.wait(10)
        busy = post(c, "connection-test", body)
        both = {"load_connected": True, "dummy_load": True}
        ptt = post(c, "ptt-test", {**body, "confirmations": both, "frequency_hz": 14074000})
        release.set()
        first.join(10)
    assert (busy.status_code, busy.json()) == (409, {"detail": "radio_busy"})
    assert ptt.status_code == 409
    assert answers == [200]


def test_the_ptt_test_keys_only_on_the_frequency_confirmed(store: Store) -> None:
    ptt = PttTester()
    c = http(setup_mode(store, ptt_tester=ptt))
    given = {"load_connected": True, "dummy_load": True}
    body = {**IC7300_CHOICES, "confirmations": given, "seconds": 3}
    r = post(c, "ptt-test", {**body, "frequency_hz": 14074000})
    assert r.status_code == 200
    assert r.json() == {"released": True, "lines": ["The radio is on 14.074000 MHz."]}
    call = ptt.calls[0]
    assert (call["seconds"], call["load"], call["confirmed"]) == (3, True, True)
    assert call["config"].radio.model == "icom-ic7300"  # the station file not yet written
    post(c, "ptt-test", {**body, "frequency_hz": 7074000})
    assert ptt.calls[1]["confirmed"] is False  # another frequency is not confirmed


def test_the_ptt_test_needs_its_statements(store: Store) -> None:
    ptt = PttTester()
    c = http(setup_mode(store, ptt_tester=ptt))
    assert post(c, "ptt-test", {**IC7300_CHOICES, "frequency_hz": 14074000}).status_code == 422
    base = {**IC7300_CHOICES, "confirmations": {"load_connected": True, "dummy_load": True}}
    assert post(c, "ptt-test", base).status_code == 422  # no frequency confirmed
    assert post(c, "ptt-test", {**base, "frequency_hz": 14074000, "seconds": 11}).status_code == 422
    vox = {**base, "ptt": "vox", "frequency_hz": 14074000}
    r = post(c, "ptt-test", vox)
    assert r.status_code == 422 and "cannot be keyed or read back" in r.json()["detail"]
    assert ptt.calls == []


def test_the_ptt_test_needs_a_dummy_load_not_just_an_open_port(store: Store) -> None:
    # The statement before the port opens accepts an antenna, or a short key-up
    # without either; the PTT test transmits for seconds, so it takes only a
    # dummy load, stated for itself.
    ptt = PttTester()
    c = http(setup_mode(store, ptt_tester=ptt))
    body = {**IC7300_CHOICES, "frequency_hz": 14074000}
    for given in ({"load_connected": True}, {"load_connected": True, "dummy_load": False}):
        r = post(c, "ptt-test", {**body, "confirmations": given})
        assert r.status_code == 422
        assert r.json()["detail"] == {"error": "confirmations_required", "needed": ["dummy_load"]}
    assert ptt.calls == []  # the radio was not opened
    view = post(c, "check", IC7300_CHOICES).json()
    assert view["ptt_confirmation"]["key"] == "dummy_load"
    assert "Dummy load" in view["ptt_confirmation"]["statement"]


# ----------------------------------------------------------- saving, and after it


class Started:
    """A stand-in for the gateway's start-up from the saved file."""

    __test__ = False

    def __init__(self, refuse: str | None = None, inhibited: str | None = None) -> None:
        self.refuse, self.inhibited = refuse, inhibited
        self.paths: list[Path] = []

    async def __call__(self, path: Path) -> Any:
        from types import SimpleNamespace

        from pyrsos.gateway.startup import StartupError

        self.paths.append(path)
        assert path.exists()  # start-up reads the file that was saved
        if self.refuse is not None:
            raise StartupError(self.refuse)
        return SimpleNamespace(started=SimpleNamespace(inhibited=self.inhibited))


SAVE = {**IC7300_CHOICES, "confirmations": {"load_connected": True}}


def saving(store: Store, tmp_path: Path, start: Started, port: int = 8080) -> SetupMode:
    setup = setup_mode(store, station_file=tmp_path / "station.toml", start=start)
    setup.port = port
    return setup


def test_save_writes_the_file_shown_and_starts_from_it(store: Store, tmp_path: Path) -> None:
    start = Started(inhibited="ptt_unverified")
    setup = saving(store, tmp_path, start)
    c = http(setup)
    shown = post(c, "check", IC7300_CHOICES).json()["file"]
    r = post(c, "save", SAVE)
    assert r.status_code == 200
    path = tmp_path / "station.toml"
    assert r.json() == {"station_file": str(path), "started": True, "inhibited": "ptt_unverified"}
    assert path.read_text(encoding="utf-8") == shown
    assert start.paths == [path] and setup.finished.is_set()
    # The setup endpoints close; nothing more is set up in this run.
    assert post(c, "check", IC7300_CHOICES).json() == {"detail": "setup_finished"}
    assert post(c, "save", SAVE).status_code == 409


@pytest.mark.parametrize(("given", "kept"), [(" kn10ab ", "KN10AB"), ("", None)])
def test_the_locator_given_with_the_callsign_is_the_stations(
    store: Store, tmp_path: Path, given: str, kept: str | None
) -> None:
    # Decision 0171: in the store, where the operator changes it later on the page.
    c = http(saving(store, tmp_path, Started()))
    assert post(c, "check", {**IC7300_CHOICES, "locator": given}).status_code == 200
    assert store.locator() is None  # nothing is kept before the save
    assert post(c, "save", {**SAVE, "locator": given}).status_code == 200
    assert store.locator() == kept


def test_the_saved_file_keeps_the_port_and_the_interface_statement(
    store: Store, tmp_path: Path
) -> None:
    from pyrsos.gateway.config import load_config

    setup = saving(store, tmp_path, Started(), port=8099)
    c = TestClient(
        create_setup_app(setup),
        base_url="http://127.0.0.1:8099",
        client=("127.0.0.1", 5000),
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    body = {
        "device": "/dev/ttyUSB3",
        "hamlib_model": 1035,
        "ptt": "rts",
        "callsign": "SV1TEU",
        "confirmations": {"rts_does_not_key": True, "load_connected": True},
    }
    shown = post(c, "check", body).json()["file"]
    assert post(c, "save", body).status_code == 200
    # The file shown is the file written, the port and the statement included.
    assert (tmp_path / "station.toml").read_text(encoding="utf-8") == shown
    config = load_config(tmp_path / "station.toml")
    assert config.api.port == 8099 and config.radio.rts_keys_transmitter is False


def test_a_file_that_exists_is_left_and_nothing_starts(store: Store, tmp_path: Path) -> None:
    path = tmp_path / "station.toml"
    path.write_text("# mine\n", encoding="utf-8")
    start = Started()
    setup = saving(store, tmp_path, start)
    r = post(http(setup), "save", SAVE)
    assert r.status_code == 409 and "exists" in r.json()["detail"]
    assert path.read_text(encoding="utf-8") == "# mine\n"
    assert start.paths == [] and not setup.finished.is_set() and not setup.saved


def test_a_start_up_that_refuses_ends_setup_and_keeps_the_file(
    store: Store, tmp_path: Path
) -> None:
    setup = saving(store, tmp_path, Started(refuse="the port may not be opened (decision 0085)"))
    r = post(http(setup), "save", SAVE)
    assert r.status_code == 409
    assert r.json()["started"] is False and "decision 0085" in r.json()["detail"]
    assert setup.refused is not None and setup.finished.is_set()
    assert (tmp_path / "station.toml").exists()


def test_choices_that_cannot_be_saved_write_nothing(store: Store, tmp_path: Path) -> None:
    setup = saving(store, tmp_path, Started())
    r = post(http(setup), "save", {**SAVE, "callsign": "SV1 TEU"})
    assert r.status_code == 422
    assert list(tmp_path.glob("station*")) == [] and not setup.saved


def test_save_needs_the_statements_made_before_the_port_opens(store: Store, tmp_path: Path) -> None:
    # Start-up opens the radio's port, so a save without the statements the
    # connection test needs creates nothing and starts nothing.
    start = Started()
    setup = saving(store, tmp_path, start)
    c = http(setup)
    generic = {"device": "/dev/ttyUSB3", "hamlib_model": 1035, "ptt": "rts", "callsign": "SV1TEU"}
    cases = [
        (IC7300_CHOICES, ["load_connected"]),
        ({**IC7300_CHOICES, "confirmations": {"load_connected": False}}, ["load_connected"]),
        ({**generic, "confirmations": {"load_connected": True}}, ["rts_does_not_key"]),
        (
            {**generic, "confirmations": {"load_connected": True, "rts_does_not_key": False}},
            ["rts_does_not_key"],
        ),
    ]
    for body, needed in cases:
        r = post(c, "save", body)
        assert r.status_code == 422
        assert r.json()["detail"] == {"error": "confirmations_required", "needed": needed}
    assert list(tmp_path.glob("station*")) == []
    assert start.paths == [] and not setup.saved and not setup.finished.is_set()
