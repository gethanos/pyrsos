# SPDX-License-Identifier: AGPL-3.0-or-later
"""The installed Hamlib: model list, serial settings, errors (Guide 4.1;
decision 0085)."""

import shutil
from collections.abc import Sequence
from pathlib import Path

import pytest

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

DATA = Path(__file__).parent / "data"


def later(number: int, mfg: str, model: str, version: str, macro: str, status: str) -> str:
    """A line as Hamlib 4.6 prints it (tests/rigctl_parse.c): the macro name in a
    12-character column before the status, so a longer name runs into it."""
    return f"{number:6d}  {mfg:<23}{model:<24}{version:<16}{macro:<12}{status}"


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


def test_hamlib_4_6_runs_the_macro_name_into_the_status() -> None:
    line = later(3088, "Xiegu", "G90", "20251102.7", "RIG_MODEL_G90", "Stable")
    assert line.endswith("RIG_MODEL_G90Stable")
    assert parse_model_line(line) == HamlibModel(
        3088, "Xiegu", "G90", "20251102.7", "Stable", "RIG_MODEL_G90"
    )
    short = later(1, "Hamlib", "Dummy", "20251102.0", "(null)", "Beta")
    assert parse_model_line(short) == HamlibModel(1, "Hamlib", "Dummy", "20251102.0", "Beta", None)
    spaced = later(2, "Hamlib", "NET", "20251102.0", "RIG_MODEL_A", "Alpha")
    assert parse_model_line(spaced) == HamlibModel(
        2, "Hamlib", "NET", "20251102.0", "Alpha", "RIG_MODEL_A"
    )


def test_a_long_name_that_overflows_its_column_is_still_read() -> None:
    name = "A model name longer than its column"
    model = parse_model_line(later(9001, "Maker", name, "20250101.1", "RIG_MODEL_X", "Beta"))
    assert model is not None and (model.name, model.version) == (name, "20250101.1")
    maker = "A manufacturer too long for it"
    model = parse_model_line(
        f"  9002  {maker}  R-1                     20250101.1      Alpha       RIG_MODEL_Y"
    )
    assert model is not None and (model.manufacturer, model.name) == (maker, "R-1")


def test_lines_of_another_shape_are_counted_not_guessed() -> None:
    text = "\n".join(
        [
            " Rig #  Mfg                    Model                   Version",
            later(3073, "Icom", "IC-7300", "20251102.1", "RIG_MODEL_IC7300", "Stable"),
            "Do not use Misc as mfg_name",
            "  3074  Icom  IC-7300  not-a-version  Stable  RIG_MODEL_X",
            "",
        ]
    )
    found = parse_model_list(text)
    assert [m.number for m in found.models] == [3073]
    assert found.unread == (
        "Do not use Misc as mfg_name",
        "  3074  Icom  IC-7300  not-a-version  Stable  RIG_MODEL_X",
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
            return later(3088, "Xiegu", "G90", "20251102.7", "RIG_MODEL_G90", "Stable") + "\n"
        return "Port type:\tRS-232\nSerial speed: 19200..19200 baud, 8N1, ctrl=NONE\n"

    hamlib = Hamlib(answer)
    assert hamlib.version() == "4.6.5"
    assert [m.number for m in hamlib.models().models] == [3088]
    assert hamlib.caps(3088) == SerialCaps(True, 19200, 19200, False)
    assert asked == [["rigctl", "--version"], ["rigctl", "-l"], ["rigctl", "-m", "3088", "-u"]]


@pytest.mark.skipif(shutil.which("rigctl") is None, reason="Hamlib is not installed")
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
