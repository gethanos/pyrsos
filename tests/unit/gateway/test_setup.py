# SPDX-License-Identifier: AGPL-3.0-or-later
"""The setup wizard (Guide 4.1; decisions 0084, 0085). A scripted operator answers
its questions; Hamlib, discovery and the connection test are replaced, so these
tests need no radio and no Hamlib."""

import argparse
import asyncio
import dataclasses
import os
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from pyrsos.gateway.config import load_config
from pyrsos.gateway.radio.discovery import (
    Discovery,
    RadioCandidate,
    SerialPort,
    SoundCard,
    UsbDevice,
)
from pyrsos.gateway.radio.hamlib import INSTALL, Hamlib, HamlibError
from pyrsos.gateway.radio.profiles import load_profiles, parse_profile
from pyrsos.gateway.radio.rigctld import ConnectionReport, RadioSettings
from pyrsos.gateway.setup import (
    Choices,
    SetupError,
    Terminal,
    Wizard,
    connection_test,
    main,
    parse_args,
    station_toml,
)
from pyrsos.gateway.store import Store
from tests.hamlib import needs_hamlib


def hamlib45(number: int, mfg: str, model: str, version: str, status: str, macro: str) -> str:
    """A line as Hamlib 4.5 prints it: the status before the macro name."""
    return f"{number:6d}  {mfg:<23}{model:<24}{version:<16}{status:<12}{macro}"


MODELS = "\n".join(
    [
        " Rig #  Mfg                    Model                   Version         Status      Macro",
        hamlib45(1035, "Yaesu", "FT-991", "20230328.15", "Stable", "RIG_MODEL_FT991"),
        hamlib45(3073, "Icom", "IC-7300", "20230109.10", "Stable", "RIG_MODEL_IC7300"),
        hamlib45(3088, "Xiegu", "G90", "20230109.4", "Stable", "RIG_MODEL_G90"),
        hamlib45(9999, "Example", "R-1", "20230101.1", "Beta", "RIG_MODEL_R1"),
    ]
)
CAPS = {
    "1035": "Port type:\tRS-232\nSerial speed: 4800..38400 bauds, 8N2 CTS/RTS\n",
    "3073": "Port type:\tRS-232\nSerial speed: 4800..115200 bauds, 8N1 \n",
    "3088": "Port type:\tRS-232\nSerial speed: 300..19200 bauds, 8N1 \n",
    "9999": "Port type:\tRS-232\nSerial speed: 1200..9600 bauds, 8N1 \n",
}


def hamlib(models: str = MODELS) -> Hamlib:
    def answer(args: Sequence[str]) -> str:
        if args[1] == "--version":
            return "rigctl Hamlib 4.5.5 Apr 05 11:43:08Z 2023 SHA=6eecd3\n"
        if args[1] == "-l":
            return models
        return CAPS[args[2]]

    return Hamlib(answer)


def broken_hamlib() -> Hamlib:
    def answer(args: Sequence[str]) -> str:
        raise HamlibError(f"{args[0]} was not found: {INSTALL}")

    return Hamlib(answer)


IC7300 = UsbDevice("1-2.1", "10c4", "ea60", "IC-7300 02038316", "Silicon Labs", "CP2102")
IC7300_PORT = SerialPort(
    "/dev/serial/by-id/usb-IC-7300-if00", "IC-7300 02038316", "/dev/ttyUSB0", IC7300, 0, True
)
CODEC = SoundCard(
    "usb-1-2.2",
    "CODEC",
    1,
    UsbDevice("1-2.2", "08bb", "2901", None, None, "USB Audio CODEC"),
    True,
    True,
)
DIGIRIG = UsbDevice("1-3.1", "10c4", "ea60", "0001", "Silicon Labs", "CP2102 USB to UART Bridge")
DIGIRIG_PORT = SerialPort(
    "/dev/serial/by-id/usb-digirig-if00", "0001", "/dev/ttyUSB1", DIGIRIG, 0, True
)
CM108 = SoundCard(
    "usb-1-3.2",
    "Device",
    2,
    UsbDevice("1-3.2", "0d8c", "013c", None, None, "USB PnP Sound Device"),
    True,
    True,
)


def found() -> Discovery:
    return Discovery(
        (IC7300_PORT, DIGIRIG_PORT),
        (CODEC, CM108),
        (
            RadioCandidate(IC7300, (IC7300_PORT,), CODEC, ("icom-ic7300",)),
            RadioCandidate(DIGIRIG, (DIGIRIG_PORT,), CM108, ()),
        ),
    )


LOAD_QUESTION = "Is an antenna or a dummy load connected (y/n)"


class Operator:
    """Answers questions from a script, in order; an empty answer takes the default."""

    def __init__(self, answers: Sequence[str]) -> None:
        self.answers = list(answers)
        self.said: list[str] = []
        self.asked: list[str] = []

    def say(self, text: str = "") -> None:
        self.said.append(text)

    def ask(self, question: str, default: str | None = None) -> str:
        self.asked.append(question)
        if not self.answers:
            raise AssertionError(f"no scripted answer for {question!r}; said: {self.said}")
        answer = self.answers.pop(0)
        return answer or (default or "")


class Tester:
    """A stand-in for the connection test: a radio that answers ``report``, and,
    where rates are tried, at the first."""

    __test__ = False  # not a test class

    def __init__(self, report: ConnectionReport | None = None) -> None:
        self.report = report or ConnectionReport(True, 7074000, "PKTUSB", 3000, False, None, ())
        self.settings: list[RadioSettings] = []
        self.rates: list[list[int]] = []

    async def __call__(
        self, settings: RadioSettings, *, rates: Sequence[int] = ()
    ) -> ConnectionReport:
        self.settings.append(settings)
        self.rates.append(list(rates))
        if rates and self.report.frequency_hz is not None:
            return dataclasses.replace(self.report, serial_speed=rates[0])
        return self.report


def wizard(op: Operator, tester: Tester | None = None, ham: Hamlib | None = None) -> Wizard:
    return Wizard(
        op, ham or hamlib(), load_profiles(), found, tester or Tester(), modem_missing=lambda: None
    )


def args(*extra: str) -> argparse.Namespace:
    return parse_args(["unused.toml", *extra])


def test_the_g90_through_its_interface(tmp_path: Path) -> None:
    # A radio without USB: the interface pairs, the model is searched and its
    # profile offered; the profile's CAT rate is not repeated in the file.
    op = Operator(["2", "g90", "1", "y", "", "", "y", "sv1teu", "", "y", "n"])
    tester = Tester()
    path = tmp_path / "station.toml"
    c = wizard(op, tester).run(path, args())
    config = load_config(path)
    assert (config.callsign, config.radio.model, config.radio.ptt) == ("SV1TEU", "xiegu-g90", "rts")
    assert config.radio.serial_speed == 19200 and config.radio.hamlib_model == 3088
    assert config.radio.serial is not None and config.radio.serial.id == DIGIRIG_PORT.id
    assert config.audio.input is not None and config.audio.input.id == "usb-1-3.2"
    assert config.modem.kind == "datac" and c.modem  # it is not a question (decision 0132)
    assert any("set_levels" in line for line in op.said)
    assert "serial_speed" not in path.read_text(encoding="utf-8")
    (s,) = tester.settings
    assert (s.hamlib_model, s.device, s.ptt, s.serial_speed, s.hardware_handshake) == (
        3088,
        DIGIRIG_PORT.id,
        "rts",
        19200,
        False,
    )
    assert any("AUX LINE IN" in line for line in c.checklist)
    assert any("choose CAT as the PTT method" in line for line in c.checklist)
    # The interface's card shares a hub with its serial port: the wizard says so.
    assert any("shares a USB hub" in line for line in op.said)
    # Verified, with where its results are: docs/radios/xiegu-g90.md.
    assert any("verified by SV1TEU (docs/radios/xiegu-g90.md)" in q for q in op.asked)


def test_an_unverified_profile_is_offered_as_such(tmp_path: Path) -> None:
    # A profile no one has verified says that its values are defaults.
    import dataclasses

    profiles = dict(load_profiles())
    profiles["xiegu-g90"] = dataclasses.replace(profiles["xiegu-g90"], verified_by=())
    op = Operator(["2", "g90", "1", "y", "", "", "y", "sv1teu", "", "y", "n"])
    Wizard(op, hamlib(), profiles, found, Tester()).run(tmp_path / "s.toml", args())
    assert any("not yet verified on real hardware" in q for q in op.asked)
    assert not any("docs/radios" in q for q in op.asked)


def test_an_ic7300_found_on_usb(tmp_path: Path) -> None:
    op = Operator(["1", "1", "", "", "", "SV1TEU", "", "y", "n"])
    path = tmp_path / "station.toml"
    c = wizard(op).run(path, args())
    config = load_config(path)
    assert (config.radio.model, config.radio.ptt, config.radio.serial_speed) == (
        "icom-ic7300",
        "rts",
        115200,  # the profile names none: Hamlib's rate, written out
    )
    assert config.radio.serial is not None and config.radio.serial.name == "IC-7300 02038316"
    assert c.checklist[0] == "SET > Connectors > DATA MOD: USB"  # the profile's, no rate line
    assert any("1. Icom IC-7300 (unverified profile)" in line for line in op.said)


def test_a_radio_without_a_profile(tmp_path: Path) -> None:
    op = Operator(["2", "example r-1", "1", "dtr", "4800", "n", "", "SV1TEU", "", "y", "n"])
    path = tmp_path / "station.toml"
    c = wizard(op).run(path, args())
    config = load_config(path)
    assert (config.radio.model, config.radio.hamlib_model, config.radio.ptt) == (None, 9999, "dtr")
    assert config.radio.serial_speed == 4800 and config.audio.input is None
    assert len(c.checklist) == 1 and "time-out timer" in c.checklist[0]


def test_a_declined_profile_leaves_the_hamlib_model(tmp_path: Path) -> None:
    op = Operator(["1", "2", "ic7300", "1", "n", "cat", "", "", "SV1TEU", "", "y", "n"])
    path = tmp_path / "station.toml"
    wizard(op).run(path, args())
    config = load_config(path)
    assert (config.radio.model, config.radio.hamlib_model, config.radio.ptt) == (None, 3073, "cat")


def test_ptt_by_cat_is_explained_and_a_line_is_not(tmp_path: Path) -> None:
    # Guide 4: setup prefers a hardware PTT line, and says so where the station
    # keys by CAT: the radio may stay in transmit after the gateway stops, as the
    # G90 did (decision 0089, point 10). What a radio does then differs by model,
    # so the note claims no more than that it may.
    by_cat = Operator(["1", "2", "ic7300", "1", "n", "cat", "", "", "SV1TEU", "", "y", "n"])
    wizard(by_cat).run(tmp_path / "cat.toml", args())
    said = [line for line in by_cat.said if "With PTT by CAT" in line]
    assert len(said) == 1
    assert "may stay in transmit" in said[0] and "cannot guarantee" in said[0]
    assert "RTS or DTR" in said[0] and "only" not in said[0]
    by_line = Operator(["2", "example r-1", "1", "dtr", "4800", "n", "", "SV1TEU", "", "y", "n"])
    wizard(by_line).run(tmp_path / "dtr.toml", args())
    assert not any("With PTT by CAT" in line for line in by_line.said)


def test_hardware_handshake_reaches_the_connection_test(tmp_path: Path) -> None:
    tester = Tester()
    op = Operator(["", "", "", "SV1TEU", "", "y", "y", "n"])
    wizard(op, tester).run(
        tmp_path / "station.toml", args("--serial", "/dev/ttyUSB3", "--model", "yaesu-ft991a")
    )
    (s,) = tester.settings
    assert (s.hamlib_model, s.serial_speed, s.hardware_handshake) == (1035, 38400, True)


def test_a_failed_connection_test_writes_nothing_unless_the_operator_says_so(
    tmp_path: Path,
) -> None:
    failing = Tester(ConnectionReport(False, None, None, None, None, None, ("no answer",)))
    path = tmp_path / "station.toml"
    with pytest.raises(SetupError, match="nothing was written"):
        wizard(Operator(["1", "1", "", "", "", "SV1TEU", "", "y", "n"]), failing).run(path, args())
    assert not path.exists()
    op = Operator(["1", "1", "", "", "", "SV1TEU", "", "y", "y"])
    wizard(op, failing).run(path, args())
    assert path.exists() and "  no answer" in op.said
    assert any("set to 115200 bps" in line for line in op.said)


def test_an_existing_file_is_kept_without_force(tmp_path: Path) -> None:
    path = tmp_path / "station.toml"
    path.write_text("mine", encoding="utf-8")
    with pytest.raises(SetupError, match="--force"):
        wizard(Operator([])).run(path, args())
    assert path.read_text(encoding="utf-8") == "mine"
    wizard(Operator(["1", "1", "", "", "", "SV1TEU", "", "y", "n"])).run(path, args("--force"))
    assert load_config(path).radio.model == "icom-ic7300"


def test_a_write_that_is_cut_short_leaves_the_station_file_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Decision 0156: the wizard wrote into the file itself.
    path = tmp_path / "station.toml"
    path.write_text("mine", encoding="utf-8")

    def full(_: int) -> None:
        raise OSError("no space left on device")

    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises((SetupError, OSError), match="no space left"):
        wizard(Operator(["1", "1", "", "", "", "SV1TEU", "", "y", "n"])).run(path, args("--force"))
    assert path.read_text(encoding="utf-8") == "mine"
    assert [p.name for p in tmp_path.iterdir()] == ["station.toml"]


def test_without_hamlib_the_wizard_stops_and_says_how_to_install_it(tmp_path: Path) -> None:
    with pytest.raises(SetupError) as e:
        wizard(Operator([]), ham=broken_hamlib()).run(tmp_path / "s.toml", args())
    assert INSTALL in str(e.value)


def test_a_profile_the_installed_hamlib_does_not_know(tmp_path: Path) -> None:
    older = "\n".join(line for line in MODELS.splitlines() if "G90" not in line)
    with pytest.raises(SetupError, match="does not know model 3088 .*update Hamlib"):
        wizard(Operator(["", ""]), ham=hamlib(older)).run(
            tmp_path / "s.toml", args("--serial", "/dev/ttyUSB0", "--model", "xiegu-g90")
        )


def test_scripted_install_with_yes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "station.toml"
    argv = [
        str(path),
        "--yes",
        "--load-connected",
        "--serial",
        "/dev/ttyUSB0",
        "--model",
        "xiegu-g90",
        "--callsign",
        "SV1TEU",
    ]
    ui = Terminal(yes=True)
    assert main(argv, ui, Wizard(ui, hamlib(), load_profiles(), found, Tester())) == 0
    assert load_config(path).radio.model == "xiegu-g90"
    out = capsys.readouterr()
    assert "PTT method (cat, rts, dtr, vox) [rts]: rts" in out.out
    no_callsign = [
        str(tmp_path / "b.toml"),
        "--yes",
        "--serial",
        "/dev/ttyUSB0",
        "--model",
        "xiegu-g90",
    ]
    assert main(no_callsign, ui, Wizard(ui, hamlib(), load_profiles(), found, Tester())) == 1
    assert "Your callsign: no default to accept with --yes" in capsys.readouterr().err


def test_the_locator_is_asked_after_the_callsign(tmp_path: Path) -> None:
    # Decision 0171: optional, and kept in the store that the gateway opens.
    path = tmp_path / "station.toml"
    answers = ["2", "g90", "1", "y", "", "", "y", "sv1teu", "KN1", "kn10", "y", "n"]
    op = Operator(answers)
    wizard(op).run(path, args())
    assert "  This is not a locator, such as KN10 or KN10AB." in op.said
    with Store(load_config(path).store_path) as store:
        assert store.locator() == "KN10"
    given = Operator([a for a in answers if a.lower() not in ("kn1", "kn10")])
    wizard(given).run(path, args("--force", "--locator", "jo62"))
    with Store(load_config(path).store_path) as store:
        assert store.locator() == "JO62"
    with pytest.raises(SetupError, match="--locator 'x': This is not a locator"):
        wizard(Operator(answers[:8])).run(path, args("--force", "--locator", "x"))


def test_bad_arguments(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main([str(tmp_path / "s.toml"), "--model", "xiegu-g90", "--hamlib-model", "3088"]) == 2
    ui = Terminal(yes=True)
    w = Wizard(ui, hamlib(), load_profiles(), found, Tester())
    assert (
        main([str(tmp_path / "s.toml"), "--yes", "--serial", "/dev/x", "--model", "nope"], ui, w)
        == 1
    )
    assert "is not a radio profile" in capsys.readouterr().err
    assert (
        main(
            [
                str(tmp_path / "s.toml"),
                "--yes",
                "--serial",
                "/dev/x",
                "--hamlib-model",
                "1",
                "--callsign",
                "SV1TEU",
            ],
            ui,
            w,
        )
        == 1
    )
    assert "no model 1" in capsys.readouterr().err


def test_strings_are_written_so_they_read_back() -> None:
    c = Choices(callsign="SV1TEU", device='/dev/serial/by-id/odd "name" \\ x', device_name="ΣΥ-1")
    c.hamlib_model, c.ptt = 9999, "cat"
    data = tomllib.loads(station_toml(c, "data/gw.sqlite3"))
    assert data["radio"]["serial"] == {"id": '/dev/serial/by-id/odd "name" \\ x', "name": "ΣΥ-1"}
    assert data["store"]["path"] == "data/gw.sqlite3"


# ------------------------------------------------- before the serial port opens


def test_declining_the_antenna_question_leaves_the_port_closed(tmp_path: Path) -> None:
    tester = Tester()
    path = tmp_path / "station.toml"
    op = Operator(["1", "1", "", "", "", "SV1TEU", "", "n", "n"])
    with pytest.raises(SetupError, match="before the connection test; nothing was written"):
        wizard(op, tester).run(path, args())
    assert tester.settings == [] and not path.exists()  # rigctld never started
    assert "The radio may transmit for a moment when the gateway connects to it." in [
        x.strip() for x in op.said
    ]
    op = Operator(["1", "1", "", "", "", "SV1TEU", "", "n", "y"])
    wizard(op, tester).run(path, args())
    assert tester.settings == [] and path.exists()


def test_the_safety_answers_must_be_typed(tmp_path: Path) -> None:
    # No default: an empty or unclear answer asks again; only "y" opens the port.
    tester = Tester()
    op = Operator(["1", "1", "", "", "", "SV1TEU", "", "", "maybe", "y", "n"])
    wizard(op, tester).run(tmp_path / "s.toml", args())
    question = LOAD_QUESTION
    assert op.asked.count(question) == 3 and len(tester.settings) == 1


def test_hardware_handshake_through_an_interface_needs_its_own_confirmation(
    tmp_path: Path,
) -> None:
    # FT-991A typed by hand: not recognized by its own USB identity.
    tester = Tester()
    op = Operator(["", "", "", "SV1TEU", "", "n", "n"])
    with pytest.raises(SetupError, match="before the connection test"):
        wizard(op, tester).run(
            tmp_path / "s.toml", args("--serial", "/dev/ttyUSB3", "--model", "yaesu-ft991a")
        )
    assert tester.settings == []
    assert any("would transmit the whole time" in line for line in op.said)
    assert op.asked[-2] == "Is this a cable that does not key the radio on RTS (y/n)"


def test_a_yaesu_on_a_generic_bridge_chip_is_asked_about_an_interface(tmp_path: Path) -> None:
    # Its CP2105 matches the profile, but an interface built on the chip would too.
    yaesu = UsbDevice("1-4", "10c4", "ea70", "01A2B3C4", "Silicon Labs", "CP2105")
    enhanced = SerialPort(
        "/dev/serial/by-id/usb-cp2105-if00", "01A2B3C4", "/dev/ttyUSB2", yaesu, 0, True
    )
    standard = SerialPort(
        "/dev/serial/by-id/usb-cp2105-if01", "01A2B3C4", "/dev/ttyUSB3", yaesu, 1, True
    )
    suggested = ("yaesu-ft710", "yaesu-ft991a")
    radio = RadioCandidate(yaesu, (enhanced, standard), None, suggested)
    tester = Tester()
    op = Operator(["1", "1", "2", "", "", "SV1TEU", "", "y", "y", "n"])
    w = Wizard(
        op, hamlib(), load_profiles(), lambda: Discovery((enhanced, standard), (), (radio,)), tester
    )
    w.run(tmp_path / "s.toml", args())
    (s,) = tester.settings
    assert (s.hamlib_model, s.device, s.hardware_handshake) == (1035, enhanced.id, True)
    assert "Is this a cable that does not key the radio on RTS (y/n)" in op.asked


def test_a_radio_named_by_its_own_usb_identity_is_not_asked_about_an_interface(
    tmp_path: Path,
) -> None:
    # A made-up radio with its own vendor ID and hardware handshake: no shipped
    # profile has both, so the profile and Hamlib's answers are written here.
    profile = parse_profile(
        "example-r9",
        {
            "name": "Example R-9",
            "hamlib_model": 9998,
            "ptt": "cat",
            "turnaround_ms": 300,
            "duty_fraction": 0.5,
            "verified_by": [],
            "usb": {"vendor": "abcd", "product": "0001"},
        },
    )
    models = MODELS + "\n" + hamlib45(9998, "Example", "R-9", "20230101.1", "Beta", "RIG_MODEL_R9")
    CAPS["9998"] = "Port type:\tRS-232\nSerial speed: 4800..38400 bauds, 8N2 CTS/RTS\n"
    device = UsbDevice("1-5", "abcd", "0001", None, "Example", "R-9")
    port = SerialPort("/dev/serial/by-id/usb-r9-if00", "R-9", "/dev/ttyACM0", device, 0, True)
    radio = RadioCandidate(device, (port,), None, ("example-r9",))
    tester = Tester()
    op = Operator(["1", "1", "", "", "SV1TEU", "", "y", "n"])
    w = Wizard(
        op,
        hamlib(models),
        {"example-r9": profile},
        lambda: Discovery((port,), (), (radio,)),
        tester,
    )
    try:
        w.run(tmp_path / "s.toml", args())
    finally:
        del CAPS["9998"]
    (s,) = tester.settings
    assert s.hardware_handshake
    assert not any("interface one that does not key" in q for q in op.asked)


def test_yes_without_load_connected_stops_before_the_port_opens(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ui = Terminal(yes=True)
    tester = Tester()
    argv = [str(tmp_path / "s.toml"), "--yes", "--serial", "/dev/ttyUSB0", "--model", "xiegu-g90"]
    argv += ["--callsign", "SV1TEU"]
    assert main(argv, ui, Wizard(ui, hamlib(), load_profiles(), found, tester)) == 1
    assert f"{LOAD_QUESTION}: no default" in capsys.readouterr().err
    assert tester.settings == []


def test_a_card_on_the_radios_own_usb_device_needs_no_hub_note(tmp_path: Path) -> None:
    radio_usb = UsbDevice("1-6", "0c26", "0036", "12001234", "Icom Inc.", "IC-705")
    port = SerialPort(
        "/dev/serial/by-id/usb-ic705-if00", "12001234", "/dev/ttyACM0", radio_usb, 0, True
    )
    card = SoundCard("usb-1-6", "IC705", 3, radio_usb, True, True)
    radio = RadioCandidate(radio_usb, (port,), card, ("icom-ic705",))
    op = Operator(["1", "1", "", "", "y", "SV1TEU", "", "y", "n"])
    w = Wizard(
        op,
        hamlib(
            MODELS
            + "\n"
            + hamlib45(3085, "Icom", "IC-705", "20230109.1", "Stable", "RIG_MODEL_IC705")
        ),
        load_profiles(),
        lambda: Discovery((port,), (card,), (radio,)),
        Tester(),
    )
    CAPS["3085"] = "Port type:\tRS-232\nSerial speed: 4800..115200 bauds, 8N1 \n"
    try:
        c = w.run(tmp_path / "s.toml", args())
    finally:
        del CAPS["3085"]
    assert c.audio == card
    assert not any("shares a USB hub" in line for line in op.said)


# ------------------------------------------- the connection test on the owned port

linux = pytest.mark.skipif(sys.platform == "win32", reason="Windows has a port of its own")


def test_the_radio_emulator_imports_without_termios() -> None:
    # The gateway tests run on Windows too and import the emulator, which uses
    # termios only when a radio is set to one CAT rate.
    root = Path(__file__).resolve().parents[3]
    code = "import sys; sys.modules['termios'] = None; import tests.radio_emulator"
    subprocess.run([sys.executable, "-c", code], cwd=root, check=True)


@linux
@needs_hamlib
def test_the_connection_test_runs_through_the_gateways_port() -> None:
    from tests.radio_emulator import TS480, KenwoodRadio, RecordedLines

    with KenwoodRadio() as radio:
        lines = RecordedLines()
        settings = RadioSettings(TS480, radio.path, "rts", 38400)
        report = asyncio.run(connection_test(settings, lines))
        assert report.ok and report.frequency_hz == 14_074_000, report.problems
        assert lines.log == ["lower"]  # lowered at opening, never raised
        assert "TX" not in radio.heard


@linux
@needs_hamlib
def test_the_cat_rate_is_found_with_the_port_opened_once() -> None:
    # Decision 0094: a radio set to 9600 bps, tried from 19200 down. The port is
    # opened, and its lines lowered, once; only its rate changes between tries,
    # so a cable that keys on RTS is not keyed again for each rate.
    from tests.radio_emulator import TS480, KenwoodRadio, RecordedLines, held_here

    with KenwoodRadio(rate=9600) as radio:
        own = held_here(radio.path)  # the emulator's own end
        lines = RecordedLines()
        settings = RadioSettings(TS480, radio.path, "rts", None)
        report = asyncio.run(connection_test(settings, lines, rates=[19200, 9600, 4800]))
        assert report.ok and report.serial_speed == 9600, report.problems
        assert lines.log == ["lower"]
        assert held_here(radio.path) == own  # closed again
        missed = asyncio.run(connection_test(settings, RecordedLines(), rates=[38400, 19200]))
        assert not missed.ok and missed.serial_speed is None
        assert missed.problems == (
            "the radio did not answer at any CAT rate it takes (38400, 19200 bps)",
        )


@linux
@needs_hamlib
def test_a_ptt_line_that_reads_high_fails_the_connection_test() -> None:
    from tests.radio_emulator import TS480, KenwoodRadio, RecordedLines

    class StuckHigh(RecordedLines):
        def lower(self, fd: int) -> None:
            self.log.append("lower")  # the driver ignores it: RTS stays high

    with KenwoodRadio() as radio:
        report = asyncio.run(
            connection_test(RadioSettings(TS480, radio.path, "rts", 38400), StuckHigh())
        )
        assert not report.ok and "the RTS line reads high on the port" in report.problems
        cat = asyncio.run(
            connection_test(RadioSettings(TS480, radio.path, "cat", 38400), StuckHigh())
        )
        assert cat.ok  # with PTT by CAT the lines are not the PTT


# ------------------------------------------------- the PTT test offer (decision 0089)


class PttTester:
    __test__ = False  # a stand-in for the PTT test, not a test class

    def __init__(self, released: bool = True, error: str | None = None) -> None:
        self.released = released
        self.error = error
        self.calls: list[tuple[Any, ...]] = []

    async def __call__(self, config: Any, ui: Any, seconds: int, load: bool, *rest: Any) -> bool:
        self.calls.append((config.radio.model, seconds, load))
        if self.error is not None:
            raise SetupError(self.error)
        return self.released


G90_ANSWERS = ["2", "g90", "1", "y", "", "", "y", "sv1teu", "", "y"]


def test_the_ptt_test_runs_only_when_the_operator_types_yes(tmp_path: Path) -> None:
    ptt = PttTester()
    w = wizard(Operator([*G90_ANSWERS, "y"]))
    w.ptt_tester = ptt
    w.run(tmp_path / "station.toml", args())
    assert ptt.calls == [("xiegu-g90", 2, False)]
    declined = PttTester()
    op = Operator([*G90_ANSWERS, ""])  # the default is no
    w = wizard(op)
    w.ptt_tester = declined
    w.run(tmp_path / "other.toml", args())
    assert declined.calls == []
    assert any("python -m pyrsos.gateway.ptt_test" in line for line in op.said)


def test_a_scripted_install_never_keys_the_radio(tmp_path: Path) -> None:
    ptt = PttTester()
    ui = Terminal(yes=True)
    w = Wizard(ui, hamlib(), load_profiles(), found, Tester())
    w.ptt_tester = ptt
    argv = [str(tmp_path / "s.toml"), "--yes", "--load-connected", "--serial", "/dev/ttyUSB0"]
    assert main([*argv, "--model", "xiegu-g90", "--callsign", "SV1TEU"], ui, w) == 0
    assert ptt.calls == []


def test_no_ptt_test_without_a_passed_connection_test(tmp_path: Path) -> None:
    ptt = PttTester()
    failed = Tester(ConnectionReport(False, None, None, None, None, None, ("no answer",)))
    w = wizard(Operator([*G90_ANSWERS, "y"]), failed)
    w.ptt_tester = ptt
    w.run(tmp_path / "s.toml", args())  # the last "y" writes the file anyway
    skipped = wizard(Operator(["2", "g90", "1", "y", "", "", "y", "sv1teu", ""]))
    skipped.ptt_tester = ptt
    skipped.run(tmp_path / "t.toml", args("--no-test"))
    assert ptt.calls == []


def test_a_ptt_test_that_stops_or_fails_keeps_the_station_file(tmp_path: Path) -> None:
    for tester in (PttTester(error="no dummy load: the radio was not opened"), PttTester(False)):
        op = Operator([*G90_ANSWERS, "y"])
        w = wizard(op)
        w.ptt_tester = tester
        path = tmp_path / f"{len(tester.calls)}-{id(tester)}.toml"
        w.run(path, args())
        assert load_config(path).radio.model == "xiegu-g90"
        assert any("run the PTT test again" in line or "stopped" in line for line in op.said)


def test_the_interface_statement_is_written_for_the_gateway(tmp_path: Path) -> None:
    # Decision 0085, point 12: the operator's answer reaches the station file.
    tester = Tester()
    op = Operator(["", "", "", "SV1TEU", "", "y", "y", "n"])
    path = tmp_path / "s.toml"
    wizard(op, tester).run(path, args("--serial", "/dev/ttyUSB3", "--model", "yaesu-ft991a"))
    assert "rts_keys_transmitter = false" in path.read_text(encoding="utf-8")
    assert load_config(path).radio.rts_keys_transmitter is False
    ic7300 = tmp_path / "ic7300.toml"
    wizard(Operator(["1", "1", "", "", "", "SV1TEU", "", "y", "n"])).run(ic7300, args())
    assert "rts_keys_transmitter" not in ic7300.read_text(encoding="utf-8")
    assert load_config(ic7300).radio.rts_keys_transmitter is None


def hamlib_with_tune(number: str) -> Hamlib:
    """The installed Hamlib, with model ``number`` able to start its tuner."""
    caps = {**CAPS, number: CAPS[number] + "VFO Ops: UP DOWN TUNE\n"}

    def answer(argv: Sequence[str]) -> str:
        if argv[1] == "--version":
            return "rigctl Hamlib 4.5.5 Apr 05 11:43:08Z 2023 SHA=6eecd3\n"
        if argv[1] == "-l":
            return MODELS
        return caps[argv[2]]

    return Hamlib(answer)


def test_setup_does_not_ask_about_the_tuner(tmp_path: Path) -> None:
    # Decision 0134: the Tune button is the permission.
    op = Operator(["1", "1", "", "", "", "SV1TEU", "", "y", "n"])
    path = tmp_path / "station.toml"
    wizard(op, ham=hamlib_with_tune("3073")).run(path, args())
    assert not any("tuner" in line for line in (*op.asked, *op.said))
    assert load_config(path).tuner.kind == "auto"


def test_the_load_statement_before_the_port_opens_is_not_the_ptt_tests(tmp_path: Path) -> None:
    # --load-connected states an antenna or a dummy load; the PTT test still
    # asks for a dummy load itself (decision 0089).
    ptt = PttTester()
    w = wizard(Operator(["2", "g90", "1", "y", "", "", "y", "sv1teu", "", "y"]))
    w.ptt_tester = ptt
    w.run(tmp_path / "station.toml", args("--load-connected"))
    assert ptt.calls == [("xiegu-g90", 2, False)]


# ------------------------------------------------- the modem (decision 0132)


def test_a_sound_card_on_a_port_of_its_own_can_be_chosen(tmp_path: Path) -> None:
    op = Operator(["2", "g90", "1", "y", "", "", "n", "1", "sv1teu", "", "y", "n"])
    path = tmp_path / "s.toml"
    c = wizard(op).run(path, args())
    config = load_config(path)
    assert config.audio.input is not None and config.audio.input.id == "usb-1-2.2"
    assert c.modem and config.modem.kind == "datac"


def test_without_a_card_or_the_modems_library_the_station_has_no_modem(tmp_path: Path) -> None:
    none = Operator(["2", "g90", "1", "y", "", "", "n", "", "sv1teu", "", "y", "n"])
    path = tmp_path / "none.toml"
    assert not wizard(none).run(path, args()).modem
    assert "[modem]" not in path.read_text(encoding="utf-8")
    assert any("sends no messages" in line for line in none.said)
    lacks = Operator(G90_ANSWERS + ["n"])
    w = wizard(lacks)
    w.modem_missing = lambda: "The modem needs the codec2 library"
    path = tmp_path / "lacks.toml"
    assert not w.run(path, args()).modem
    config = load_config(path)
    assert config.audio.input is not None and config.modem.kind == "none"
    assert any("codec2 library. Then run setup again" in line for line in lacks.said)
