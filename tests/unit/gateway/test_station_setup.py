# SPDX-License-Identifier: AGPL-3.0-or-later
"""Station setup's shared module (decision 0094, points 4, 5 and 8): the choices,
their checks and the station file, as both front ends use them."""

import os
from dataclasses import replace
from pathlib import Path

import pytest

from pyrsos.gateway import station_setup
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
    StationFileExists,
    check_callsign,
    confirmations,
    create_station_file,
    default_rate,
    paired_card,
    remove_stale_temporaries,
    safe_to_open,
    set_model,
    set_ptt,
    set_rate,
    set_sound_card,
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
    set_rate(c, 19200)  # asked again: the last rate; the connection test finds it wrong
    assert c.serial_speed == 19200 and not any("CAT rate" in x for x in c.checklist)
    with pytest.raises(InvalidChoice):
        set_rate(c, 12345)
    assert check_callsign(" sv1teu ") == "SV1TEU"
    with pytest.raises(InvalidChoice):
        check_callsign("SV1 TEU")


def test_an_untested_system_asks_before_any_port_opens(monkeypatch: pytest.MonkeyPatch) -> None:
    own = Choices(caps=SerialCaps(True), own_usb=True, ptt="cat")
    assert confirmations(own) == []
    monkeypatch.setattr(station_setup, "UNTESTED", True)  # a Mac (decision 0182)
    assert confirmations(own) == [LOAD_CONFIRMATION]


def test_the_confirmations_before_the_port_opens() -> None:
    # The radio's own USB port: a statement only with PTT on one of its lines.
    own = Choices(caps=SerialCaps(True, hardware_handshake=True), own_usb=True, ptt="cat")
    assert confirmations(own) == []
    for line in ("rts", "dtr"):
        assert confirmations(replace(own, ptt=line)) == [LOAD_CONFIRMATION]
    # An interface's port: its wiring is unknown, so always, whatever the PTT.
    assert confirmations(Choices(ptt="cat")) == [LOAD_CONFIRMATION]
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
        c.caps = SerialCaps(True, 4800, 115200)
        set_ptt(c, "rts")
        set_rate(c, 115200)
        return c

    text = station_toml(choices(), "gateway.sqlite3")
    assert text == station_toml(choices(), "gateway.sqlite3")
    path = tmp_path / "station.toml"
    path.write_text(text, encoding="utf-8")
    config = load_config(path)
    assert config.tuner.kind == "auto"  # the Tune button is the permission (0134)
    assert config.notes == ()
    assert config.radio.serial_speed == 115200 and config.radio.ptt == "rts"


# ------------------------------------------------- creating the station file (0094)


def ic7300_file(port: int = 8080) -> str:
    c = Choices(callsign="SV1TEU", device="/dev/serial/by-id/usb-x")
    set_model(c, models(3073), None, PROFILES["icom-ic7300"])
    c.caps = SerialCaps(True, 4800, 115200)
    set_ptt(c, "rts")
    set_rate(c, 115200)
    return station_toml(c, "gateway.sqlite3", port)


def test_a_station_file_is_created_never_replaced(tmp_path: Path) -> None:
    path = tmp_path / "station.toml"
    config = create_station_file(path, ic7300_file(), PROFILES)
    assert config.radio.model == "icom-ic7300" and config.api.port == 8080
    assert "[api]" not in path.read_text(encoding="utf-8")
    first = path.read_text(encoding="utf-8")
    with pytest.raises(StationFileExists):
        create_station_file(path, ic7300_file(8099), PROFILES)
    assert path.read_text(encoding="utf-8") == first  # left as it is
    assert sorted(p.name for p in tmp_path.iterdir()) == ["station.toml"]  # no temporary left


def test_the_port_setup_ran_on_is_kept(tmp_path: Path) -> None:
    config = create_station_file(tmp_path / "station.toml", ic7300_file(8099), PROFILES)
    assert config.api.port == 8099


def test_a_file_that_does_not_read_back_is_removed(tmp_path: Path) -> None:
    path = tmp_path / "station.toml"
    with pytest.raises(SetupError, match="did not read back and was removed"):
        create_station_file(path, "[station]\ncallsign = 5\n", PROFILES)
    assert list(tmp_path.iterdir()) == []


def test_a_file_is_replaced_in_one_step_or_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Decision 0156, for the setup in the terminal with --force.
    path = tmp_path / "station.toml"
    path.write_text("mine", encoding="utf-8")
    with pytest.raises(SetupError, match="did not read back"):
        create_station_file(path, "[station]\ncallsign = 5\n", PROFILES, replace_it=True)
    assert path.read_text(encoding="utf-8") == "mine"

    def refuse(*_: object) -> None:
        raise OSError("in use")

    with monkeypatch.context() as m, pytest.raises(SetupError, match="cannot be replaced: in use"):
        m.setattr(os, "replace", refuse)
        create_station_file(path, ic7300_file(), PROFILES, replace_it=True)
    assert path.read_text(encoding="utf-8") == "mine"
    assert create_station_file(path, ic7300_file(8099), PROFILES, replace_it=True).api.port == 8099
    assert sorted(p.name for p in tmp_path.iterdir()) == ["station.toml"]


def test_what_a_killed_save_left_is_removed(tmp_path: Path) -> None:
    path = tmp_path / "station.toml"
    left = tmp_path / ".station.toml.0a1b2c3d4e5f.setup-tmp"
    left.write_text("half", encoding="utf-8")
    other = tmp_path / ".other.toml.0a1b2c3d4e5f.setup-tmp"
    other.write_text("not ours", encoding="utf-8")
    assert remove_stale_temporaries(path) == [left]
    assert not left.exists() and other.exists()


def test_when_the_modem_goes_on_the_sound_card() -> None:
    # Decision 0132: never a question, and off only with the reason.
    usb = UsbDevice("1-2", "0d8c", "0014", None, "USB Audio")
    card = SoundCard("usb-1-2", "Device", 1, usb, capture=True, playback=True)
    c = Choices(ptt="rts")
    assert set_sound_card(c, card, lambda: None) is None and c.modem and c.audio == card
    for ptt, chosen, missing, says in (
        ("rts", None, None, "No sound card"),
        ("vox", card, None, "With VOX"),
        ("rts", replace(card, capture=False), None, "cannot both"),
        ("rts", card, "It needs codec2", "It needs codec2. Then run setup again"),
    ):
        c.ptt = ptt
        note = set_sound_card(c, chosen, lambda missing=missing: missing)
        assert note is not None and says in note and not c.modem and c.audio == chosen
        assert "[modem]" not in station_toml(c, "s.sqlite3")
