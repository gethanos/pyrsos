# SPDX-License-Identifier: AGPL-3.0-or-later
"""The installed Hamlib: model list, serial settings, errors (Guide 4.1;
decision 0085)."""

from collections.abc import Sequence
from pathlib import Path

import pytest

from pyrsos.gateway.radio import hamlib
from pyrsos.gateway.radio.hamlib import (
    INSTALL,
    Hamlib,
    HamlibError,
    HamlibModel,
    SerialCaps,
    parse_caps,
    parse_model_line,
    parse_model_list,
    run,
)
from tests.hamlib import needs_hamlib

DATA = Path(__file__).parent / "data"


def line(number: int, mfg: str, model: str, version: str, status: str, macro: str) -> str:
    """A line as rigctl -l prints it (tests/rigctl_parse.c): the status before the
    macro name, in every release."""
    return f"{number:6d}  {mfg:<23}{model:<24}{version:<16}{status:<12}{macro}"


def test_hamlib_4_5_lists_status_before_the_macro_name() -> None:
    found = parse_model_list((DATA / "rigctl-l-4.5.5.txt").read_text(encoding="utf-8"))
    assert found.unread == ()
    g90 = found.find(3088)
    assert g90 == HamlibModel(3088, "Xiegu", "G90", "20230109.4", "Stable", "RIG_MODEL_G90")
    assert found.find(5) == HamlibModel(
        5, "TRXManager", "TRXManager 5.7.630+", "20210613.0", "Stable", "RIG_MODEL_TRXMANAGER_RIG"
    )
    assert found.find(2034) is not None and found.find(2034).macro is None  # "(null)"
    assert found.find(32003) is not None and found.find(32003).version == "20220113.0f"
    assert len(found.models) == 12


def test_hamlib_4_6_lines_with_no_model_name_or_a_longer_version() -> None:
    # Lines rigctl -l of Hamlib 4.6.2 printed on a station; all three were left out
    # before: FLRig and Thetis have no model name, the PRM8060 a version with two dots.
    found = parse_model_list((DATA / "rigctl-l-4.6.2.txt").read_text(encoding="utf-8"))
    assert found.unread == ()
    assert found.find(4) == HamlibModel(4, "FLRig", "", "20250107.0", "Stable", "RIG_MODEL_FLRIG")
    flrig = found.find(4)
    assert flrig is not None and flrig.label == "FLRig"
    thetis = found.find(2054)
    assert thetis is not None and (thetis.label, thetis.macro) == ("Thetis", "RIG_MODEL_THETIS")
    assert found.find(28001) == HamlibModel(
        28001, "Philips/Simoco", "PRM8060", "20231002.0.0", "Stable", "RIG_MODEL_PRM8060"
    )
    assert [m.number for m in found.search("flrig")] == [4]


def test_a_long_name_that_overflows_its_column_is_still_read() -> None:
    name = "A model name longer than its column"
    model = parse_model_line(line(9001, "Maker", name, "20250101.1", "Beta", "RIG_MODEL_X"))
    assert model is not None and (model.name, model.version) == (name, "20250101.1")
    maker = "A manufacturer too long for it"
    model = parse_model_line(
        f"  9002  {maker}  R-1                     20250101.1      Alpha       RIG_MODEL_Y"
    )
    assert model is not None and (model.manufacturer, model.name) == (maker, "R-1")


def test_lines_of_another_shape_are_counted_not_guessed() -> None:
    # The macro name before the status, as no release prints it: counted, not read.
    swapped = (
        f"{3078:6d}  {'Icom':<23}{'IC-7610':<24}{'20251102.1':<16}{'RIG_MODEL_IC7610':<12}Stable"
    )
    text = "\n".join(
        [
            " Rig #  Mfg                    Model                   Version",
            line(3073, "Icom", "IC-7300", "20251102.1", "Stable", "RIG_MODEL_IC7300"),
            "Do not use Misc as mfg_name",
            "  3074  Icom  IC-7300  not-a-version  Stable  RIG_MODEL_X",
            swapped,
            "",
        ]
    )
    found = parse_model_list(text)
    assert [m.number for m in found.models] == [3073]
    assert found.unread == (
        "Do not use Misc as mfg_name",
        "  3074  Icom  IC-7300  not-a-version  Stable  RIG_MODEL_X",
        swapped,
    )


def test_search_ignores_case_hyphens_and_spaces() -> None:
    found = parse_model_list((DATA / "rigctl-l-4.5.5.txt").read_text(encoding="utf-8"))
    assert [m.number for m in found.search("ic7300")] == [3073]
    assert [m.number for m in found.search("xiegu g 90")] == [3088]
    assert [m.number for m in found.search("yaesu ft")] == [1035, 1049]
    assert found.search("no such radio") == ()


def test_serial_caps_in_both_formats() -> None:
    old = "Port type:\tRS-232\nSerial speed: 4800..38400 bauds, 8N2 CTS/RTS\n"
    new = "Port type:\tRS-232\nSerial speed: 4800..38400 baud, 8N2, ctrl=CTS/RTS\n"
    for text in (old, new):
        assert parse_caps(text) == SerialCaps(True, 4800, 38400, True)
    for text in (
        "Port type:\tRS-232\nSerial speed: 300..19200 bauds, 8N1 \n",
        "Port type:\tRS-232\nSerial speed: 300..19200 baud, 8N1, ctrl=NONE\n",
    ):
        assert parse_caps(text) == SerialCaps(True, 300, 19200, False)
    assert parse_caps("Port type:\tNetwork link\n") == SerialCaps(False)
    with pytest.raises(HamlibError, match="no port type"):
        parse_caps("Model name:\tX\n")
    with pytest.raises(HamlibError, match="no serial speed"):
        parse_caps("Port type:\tRS-232\n")


def test_whether_hamlib_can_start_the_radios_tuner() -> None:
    # Decision 0090: Hamlib starts a built-in tuner with the VFO operation TUNE.
    # The G90's dump as Hamlib 4.5.5 and 4.6.2 print it: TUNE, and no TUNER function.
    g90 = (
        "Port type:\tRS-232\nSerial speed: 19200..19200 baud, 8N1, ctrl=NONE\n"
        "Get functions: NB COMP VOX TONE TSQL SBKIN FBKIN ANF NR MON MN ARO LOCK VSC \n"
        "VFO Ops: CPY XCHG FROM_VFO TO_VFO MCL TUNE \n"
    )
    assert parse_caps(g90) == SerialCaps(True, 19200, 19200, False, tune=True)
    assert not parse_caps(g90.replace(" TUNE ", " ")).tune
    assert not parse_caps(g90.replace("VFO Ops: ", "VFO Ops: TUNER_X ").replace(" TUNE ", " ")).tune
    assert parse_caps("Port type:\tNetwork link\nVFO Ops: TUNE\n") == SerialCaps(False, tune=True)


def test_the_modes_hamlib_knows_for_a_model() -> None:
    # Decision 0132: PKTUSB is the data mode; Hamlib 4.5.5 lists none for the TS-480.
    caps = parse_caps(
        "Port type:\tRS-232\nMode list: AM CW USB LSB PKTUSB \n"
        "Serial speed: 19200..19200 baud, 8N1, ctrl=NONE\n"
    )
    assert caps.modes == {"AM", "CW", "USB", "LSB", "PKTUSB"}


def test_a_missing_rigctl_says_how_to_install_hamlib() -> None:
    with pytest.raises(HamlibError) as e:
        run(["pyrsos-no-such-rigctl", "-l"])
    assert INSTALL in str(e.value)


def test_failures_are_named_and_nothing_falls_back() -> None:
    def failing(args: Sequence[str]) -> str:
        raise HamlibError(f"{args[0]} failed: exit status 2")

    with pytest.raises(HamlibError, match="failed"):
        Hamlib(failing).models()

    def empty(args: Sequence[str]) -> str:
        return " Rig #  Mfg  Model\nsomething else\n"

    with pytest.raises(HamlibError, match="no model that can be read"):
        Hamlib(empty).models()
    with pytest.raises(HamlibError, match="names no Hamlib version"):
        Hamlib(empty).version()


def test_the_commands_hamlib_is_asked() -> None:
    asked: list[list[str]] = []

    def answer(args: Sequence[str]) -> str:
        asked.append(list(args))
        if args[1] == "--version":
            return "rigctl Hamlib 4.6.5 2025-10-08T00:00:00Z SHA=abc123\n"
        if args[1] == "-l":
            return line(3088, "Xiegu", "G90", "20251102.7", "Stable", "RIG_MODEL_G90") + "\n"
        return "Port type:\tRS-232\nSerial speed: 19200..19200 baud, 8N1, ctrl=NONE\n"

    hamlib = Hamlib(answer)
    assert hamlib.version() == "4.6.5"
    assert [m.number for m in hamlib.models().models] == [3088]
    assert hamlib.caps(3088) == SerialCaps(True, 19200, 19200, False)
    assert asked == [["rigctl", "--version"], ["rigctl", "-l"], ["rigctl", "-m", "3088", "-u"]]


@needs_hamlib
def test_the_installed_hamlib() -> None:
    hamlib = Hamlib()
    assert hamlib.version()
    found = hamlib.models()
    g90 = found.find(3088)
    assert g90 is not None and g90.label == "Xiegu G90"
    g90_caps = hamlib.caps(3088)
    assert (g90_caps.serial, g90_caps.rate_max, g90_caps.hardware_handshake) == (True, 19200, False)
    assert hamlib.caps(1035).hardware_handshake  # FT-991: RTS is flow control
    assert not hamlib.caps(1).serial  # the dummy radio has no serial port


def test_windows_takes_the_hamlib_that_the_installation_brought(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(hamlib.sys, "platform", "win32")
    assert hamlib.program("rigctld") == "rigctld"  # the one on the path, if any
    own = tmp_path / "Pyrsos" / "hamlib-w64-4.7.1" / "bin" / "rigctld.exe"
    own.parent.mkdir(parents=True)
    own.write_bytes(b"")
    assert hamlib.program("rigctld") == str(own)
    monkeypatch.setattr(hamlib.sys, "platform", "linux")
    assert hamlib.program("rigctld") == "rigctld"


def test_a_hamlib_too_old_for_windows_is_refused() -> None:
    for good in ("4.6", "4.7.1", "5.0~git"):
        hamlib.refuse_old(good)
    with pytest.raises(HamlibError, match=r"Hamlib 4.5.5 is too old"):
        hamlib.refuse_old("4.5.5")
