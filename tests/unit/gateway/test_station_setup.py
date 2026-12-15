# SPDX-License-Identifier: AGPL-3.0-or-later
"""Station setup's shared module (decision 0094, points 4, 5 and 8): the choices,
their checks and the station file, as both front ends use them."""

from pathlib import Path

import pytest

from pyrsos.gateway.config import load_config
from pyrsos.gateway.radio.discovery import RadioCandidate, SerialPort, SoundCard, UsbDevice
from pyrsos.gateway.radio.hamlib import ModelList, SerialCaps, parse_model_line
from pyrsos.gateway.radio.profiles import load_profiles
from pyrsos.gateway.station_setup import (
    LOAD_CONFIRMATION,
    RTS_CONFIRMATION,
    Choices,
    InvalidChoice,
    SetupError,
    check_bands,
    check_callsign,
    confirmations,
    default_rate,
    paired_card,
    parse_bands_khz,
    safe_to_open,
    set_model,
    set_ptt,
    set_rate,
    set_tuner,
    station_toml,
)

PROFILES = load_profiles()


def models(*numbers: int) -> ModelList:
    names = {3073: ("Icom", "IC-7300"), 3088: ("Xiegu", "G90"), 1035: ("Yaesu", "FT-991")}
    found = []
    for n in numbers:
        mfg, model = names[n]
        line = f"{n:6d}  {mfg:<23}{model:<24}{'20230101.1':<16}{'Stable':<12}RIG_MODEL_X"
        found.append(parse_model_line(line))
    return ModelList(tuple(m for m in found if m is not None), ())


def test_bands_in_khz() -> None:
    assert parse_bands_khz("7000-7200, 14000-14350") == (
        (7_000_000, 7_200_000),
        (14_000_000, 14_350_000),
    )
    assert parse_bands_khz("3500.5-3600;") == ((3_500_500, 3_600_000),)
    assert parse_bands_khz("14000.001-14000.002") == ((14_000_001, 14_000_002),)
    bad_ones = ("", " , ", "14000", "14350-14000", "a-b", "0-100", "1e3-2e3", "-5-10")
    # numbers that float() reads but are no frequency, or overflow when rounded
    bad_ones += ("1e309-2e309", "inf-1", "7000-inf", "nan-5", "7000-7200.0001", "1_000-2_000")
    for bad in bad_ones:
        with pytest.raises(InvalidChoice):
            parse_bands_khz(bad)


def test_bands_in_hz_as_the_browser_sends_them() -> None:
    assert check_bands([[7_000_000, 7_200_000]]) == ((7_000_000, 7_200_000),)
    for bad in ([], [[1]], [[2, 1]], [[1.5, 2]], [[True, 2]], [[0, 5]]):
        with pytest.raises(InvalidChoice):
            check_bands(bad)  # type: ignore[arg-type]


def test_a_tuner_only_where_hamlib_can_start_it() -> None:
    c = Choices(caps=SerialCaps(True))
    with pytest.raises(InvalidChoice, match="no TUNE"):
        set_tuner(c, [[14_000_000, 14_350_000]])
    set_tuner(c, None)
    assert c.tuner_bands == ()
    c.caps = SerialCaps(True, tune=True)
    set_tuner(c, [[14_000_000, 14_350_000]])
    assert c.tuner_bands == ((14_000_000, 14_350_000),)


def test_a_profile_the_installed_hamlib_does_not_know_stops_setup() -> None:
    with pytest.raises(SetupError, match="update Hamlib"):
        set_model(Choices(), models(3088), None, PROFILES["icom-ic7300"])
    with pytest.raises(InvalidChoice):
        set_model(Choices(), models(3088), None)


def test_ptt_rate_and_callsign_are_checked() -> None:
    c = Choices()
    assert set_ptt(c, "cat") is not None  # the note about PTT by CAT
    assert set_ptt(c, "rts") is None and c.ptt == "rts"
    with pytest.raises(InvalidChoice):
        set_ptt(c, "relay")
    set_model(c, models(3073), None, PROFILES["icom-ic7300"])
    c.caps = SerialCaps(True, 4800, 115200)
    assert default_rate(c) == 115200
    set_rate(c, 115200)
    set_rate(c, 19200)  # asked again: one checklist line, the last rate
    assert [x for x in c.checklist if "CAT rate" in x] == ["Set the radio's CAT rate to 19200 bps"]
    with pytest.raises(InvalidChoice):
        set_rate(c, 12345)
    assert check_callsign(" sv1teu ") == "SV1TEU"
    with pytest.raises(InvalidChoice):
        check_callsign("SV1 TEU")


def test_the_confirmations_before_the_port_opens() -> None:
    own = Choices(caps=SerialCaps(True, hardware_handshake=True), own_usb=True)
    assert confirmations(own) == [LOAD_CONFIRMATION]
    generic = Choices(caps=SerialCaps(True, hardware_handshake=True))
    assert confirmations(generic) == [RTS_CONFIRMATION, LOAD_CONFIRMATION]
    assert not safe_to_open(generic, {"load_connected": True})
    assert not safe_to_open(generic, {"rts_does_not_key": False, "load_connected": True})
    assert generic.rts_keys_transmitter is None
    assert safe_to_open(generic, {"rts_does_not_key": True, "load_connected": True})
    assert generic.rts_keys_transmitter is False  # the statement, for the station file


def test_a_card_paired_through_a_hub_comes_with_a_note() -> None:
    radio = UsbDevice("1-3.1", "10c4", "ea60", "0001", "Silicon Labs", "CP2102")
    port = SerialPort("/dev/serial/by-id/x", "0001", "/dev/ttyUSB1", radio, 0, True)
    card = SoundCard(
        "usb-1-3.2", "Device", 2, UsbDevice("1-3.2", "0d8c", "013c", None, None, None), True, True
    )
    found, note = paired_card(RadioCandidate(radio, (port,), card, ()))
    assert found is card and note is not None and "shares a USB hub" in note
    assert paired_card(None) == (None, None)


def test_the_same_choices_write_the_same_file_and_it_reads_back(tmp_path: Path) -> None:
    def choices() -> Choices:
        c = Choices(callsign="SV1TEU", device="/dev/serial/by-id/usb-x", device_name="x")
        set_model(c, models(3073), None, PROFILES["icom-ic7300"])
        c.caps = SerialCaps(True, 4800, 115200, tune=True)
        set_ptt(c, "rts")
        set_rate(c, 115200)
        set_tuner(c, [[14_000_000, 14_350_000], [7_000_000, 7_200_000]])
        return c

    text = station_toml(choices(), "gateway.sqlite3")
    assert text == station_toml(choices(), "gateway.sqlite3")
    path = tmp_path / "station.toml"
    path.write_text(text, encoding="utf-8")
    config = load_config(path)
    assert config.tuner.kind == "builtin"
    assert config.tuner.bands == ((14_000_000, 14_350_000), (7_000_000, 7_200_000))
    assert config.radio.serial_speed == 115200 and config.radio.ptt == "rts"
