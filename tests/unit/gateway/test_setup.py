# SPDX-License-Identifier: AGPL-3.0-or-later
"""The setup wizard (Guide 4.1; decisions 0084, 0085). A scripted operator answers
its questions; Hamlib, discovery and the connection test are replaced, so these
tests need no radio and no Hamlib."""

import argparse
import tomllib
from collections.abc import Sequence
from pathlib import Path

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
from pyrsos.gateway.radio.profiles import load_profiles
from pyrsos.gateway.radio.rigctld import ConnectionReport, RigctldSettings
from pyrsos.gateway.setup import (
    Choices,
    SetupError,
    Terminal,
    Wizard,
    main,
    parse_args,
    station_toml,
)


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
    __test__ = False  # a stand-in for the connection test, not a test class

    def __init__(self, report: ConnectionReport | None = None) -> None:
        self.report = report or ConnectionReport(True, 7074000, "PKTUSB", 3000, False, None, ())
        self.settings: list[RigctldSettings] = []

    async def __call__(self, settings: RigctldSettings) -> ConnectionReport:
        self.settings.append(settings)
        return self.report


def wizard(op: Operator, tester: Tester | None = None, ham: Hamlib | None = None) -> Wizard:
    return Wizard(op, ham or hamlib(), load_profiles(), found, tester or Tester())


def args(*extra: str) -> argparse.Namespace:
    return parse_args(["unused.toml", *extra])


def test_the_g90_through_its_interface(tmp_path: Path) -> None:
    # A radio without USB: the interface pairs, the model is searched and its
    # profile offered; the profile's CAT rate is not repeated in the file.
    op = Operator(["2", "g90", "1", "y", "", "", "y", "sv1teu"])
    tester = Tester()
    path = tmp_path / "station.toml"
    c = wizard(op, tester).run(path, args())
    config = load_config(path)
    assert (config.callsign, config.radio.model, config.radio.ptt) == ("SV1TEU", "xiegu-g90", "cat")
    assert config.radio.serial_speed == 19200 and config.radio.hamlib_model == 3088
    assert config.radio.serial is not None and config.radio.serial.id == DIGIRIG_PORT.id
    assert config.audio.input is not None and config.audio.input.id == "usb-1-3.2"
    assert "serial_speed" not in path.read_text(encoding="utf-8")
    (s,) = tester.settings
    assert (s.hamlib_model, s.device, s.ptt, s.serial_speed, s.hardware_handshake) == (
        3088,
        DIGIRIG_PORT.id,
        "cat",
        19200,
        False,
    )
    assert any("AUX LINE IN" in line for line in c.checklist)
    assert any("not yet verified on real hardware" in q for q in op.asked)


def test_an_ic7300_found_on_usb(tmp_path: Path) -> None:
    op = Operator(["1", "1", "", "", "", "SV1TEU"])
    path = tmp_path / "station.toml"
    c = wizard(op).run(path, args())
    config = load_config(path)
    assert (config.radio.model, config.radio.ptt, config.radio.serial_speed) == (
        "icom-ic7300",
        "rts",
        115200,  # the profile names none: Hamlib's rate, written out
    )
    assert config.radio.serial is not None and config.radio.serial.name == "IC-7300 02038316"
    assert c.checklist[0] == "Set the radio's CAT rate to 115200 bps"
    assert any("1. Icom IC-7300 (unverified profile)" in line for line in op.said)


def test_a_radio_without_a_profile(tmp_path: Path) -> None:
    op = Operator(["2", "example r-1", "1", "dtr", "4800", "n", "SV1TEU"])
    path = tmp_path / "station.toml"
    c = wizard(op).run(path, args())
    config = load_config(path)
    assert (config.radio.model, config.radio.hamlib_model, config.radio.ptt) == (None, 9999, "dtr")
    assert config.radio.serial_speed == 4800 and config.audio.input is None
    assert c.checklist[0] == "Set the radio's CAT rate to 4800 bps"
    assert any("time-out timer" in line for line in c.checklist)


def test_a_declined_profile_leaves_the_hamlib_model(tmp_path: Path) -> None:
    op = Operator(["1", "2", "ic7300", "1", "n", "cat", "", "", "SV1TEU"])
    path = tmp_path / "station.toml"
    wizard(op).run(path, args())
    config = load_config(path)
    assert (config.radio.model, config.radio.hamlib_model, config.radio.ptt) == (None, 3073, "cat")


def test_hardware_handshake_reaches_the_connection_test(tmp_path: Path) -> None:
    tester = Tester()
    op = Operator(["", "", "SV1TEU"])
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
        wizard(Operator(["1", "1", "", "", "", "SV1TEU", "n"]), failing).run(path, args())
    assert not path.exists()
    op = Operator(["1", "1", "", "", "", "SV1TEU", "y"])
    wizard(op, failing).run(path, args())
    assert path.exists() and "  no answer" in op.said
    assert any("CAT rate is 115200 bps" in line for line in op.said)


def test_an_existing_file_is_kept_without_force(tmp_path: Path) -> None:
    path = tmp_path / "station.toml"
    path.write_text("mine", encoding="utf-8")
    with pytest.raises(SetupError, match="--force"):
        wizard(Operator([])).run(path, args())
    assert path.read_text(encoding="utf-8") == "mine"
    wizard(Operator(["1", "1", "", "", "", "SV1TEU"])).run(path, args("--force"))
    assert load_config(path).radio.model == "icom-ic7300"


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
    assert "PTT method (cat, rts, dtr, vox) [cat]: cat" in out.out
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
