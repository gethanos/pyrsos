# SPDX-License-Identifier: AGPL-3.0-or-later
"""The station file and device resolution (Guide 4.1; decisions 0018, 0052; T5.4)."""

import sys
from pathlib import Path

import pytest

from pyrsos.gateway.config import ConfigError, load_config
from pyrsos.gateway.devices import Device, DeviceError, DeviceRef, resolve
from pyrsos.gateway.radio.profiles import ProfileError, parse_profile
from pyrsos.gateway.radio.station import STATION_CHANNEL, TUNE_CARRIER, station_policy

FULL = """
[station]
callsign = "SV1TEU"

[radio]
kind = "rigctld"
model = "icom-ic7300"
ptt = "cat"
serial = { id = "/dev/serial/by-id/usb-IC-7300-if00", name = "IC-7300" }

[audio]
input = { id = "usb-1-2", name = "USB Audio CODEC" }
output = { id = "usb-1-2", name = "USB Audio CODEC" }

[tuner]
kind = "none"
tune_on_new_frequency = false

[limits]
duty_fraction = 0.4
max_key_down_s = 20

[store]
path = "data/gateway.sqlite3"

[log]
path = "@LOG@"
json = true
max_bytes = 1048576
backups = 3

[im]
max_text = 2048
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "station.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_a_full_station_file(tmp_path: Path) -> None:
    # An absolute path on this platform (with a drive on Windows), written with
    # forward slashes, which every platform accepts in the station file.
    log = (tmp_path / "logs" / "gateway.log").resolve()
    c = load_config(write(tmp_path, FULL.replace("@LOG@", log.as_posix())))
    assert c.callsign == "SV1TEU" and c.radio.model == "icom-ic7300"
    assert c.radio.profile is not None and c.radio.hamlib_model == 3073
    assert c.radio.ptt == "cat"  # the file's choice over the profile's
    assert c.radio.serial == DeviceRef("/dev/serial/by-id/usb-IC-7300-if00", "IC-7300")
    assert c.audio.input == DeviceRef("usb-1-2", "USB Audio CODEC")
    assert (c.tuner.kind, c.tuner.tune_on_new_frequency) == ("none", False)
    assert (c.limits.duty_fraction, c.limits.max_key_down_s) == (0.4, 20)
    assert c.store_path == tmp_path.resolve() / "data/gateway.sqlite3"  # relative to the file
    assert c.log.path == log and c.log.json  # an absolute path is kept as it is
    assert (c.log.max_bytes, c.log.backups, c.im_max_text) == (1048576, 3, 2048)


def test_a_minimal_simulated_station(tmp_path: Path) -> None:
    c = load_config(
        write(
            tmp_path,
            '[station]\ncallsign = "QD1ABC"\n[radio]\nkind = "sim"\n[store]\npath = "s.db"\n',
        )
    )
    assert c.radio.kind == "sim" and c.radio.serial is None and c.log.path is None
    assert (c.limits.duty_fraction, c.im_max_text, c.tuner.kind) == (0.5, 4096, "auto")
    assert (
        load_config(
            write(
                tmp_path,
                '[station]\ncallsign = "QD1ABC"\n[radio]\nkind = "sim"\n'
                '[store]\npath = "s.db"\n[limits]\nduty_fraction = 1\n',
            )
        ).limits.duty_fraction
        == 1.0
    )


def test_every_problem_is_reported_at_once(tmp_path: Path) -> None:
    bad = """
[station]
callsign = "sv1teu"
colour = "red"

[radio]
kind = "rigctld"
ptt = "foot"

[limits]
duty_fraction = 2.0
max_key_down_s = "thirty"

[log]
backups = true

[extras]
x = 1
"""
    with pytest.raises(ConfigError) as caught:
        load_config(write(tmp_path, bad))
    problems = "\n".join(caught.value.problems)
    for expected in (
        "unknown section [extras]",
        "section [store] is missing",
        "unknown key station.colour",
        "station.callsign 'sv1teu' is not a valid wire callsign",
        "radio.ptt must be one of",
        "radio.serial is required",
        "radio.model is required",
        "limits.duty_fraction must be 0.01 to 1.0",
        "limits.max_key_down_s must be int",
        "log.backups must be int",
        "store.path is missing",
    ):
        assert expected in problems, expected


def test_a_file_that_cannot_be_read_in_full(tmp_path: Path) -> None:
    for text in ('[station]\ncallsign = "SV1TEU', ""):
        path = tmp_path / "absent.toml" if text == "" else write(tmp_path, text)
        with pytest.raises(ConfigError, match="cannot be read in full"):
            load_config(path)
    binary = tmp_path / "binary.toml"
    binary.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(ConfigError, match="cannot be read in full"):
        load_config(binary)


def test_malformed_tables_and_devices(tmp_path: Path) -> None:
    text = """
station = "SV1TEU"
[radio]
kind = "sim"
serial = { id = "", name = "x" }
[audio]
input = "usb-1"
output = { name = "no id" }
[store]
path = "s.db"
"""
    with pytest.raises(ConfigError) as caught:
        load_config(write(tmp_path, text))
    problems = "\n".join(caught.value.problems)
    assert "[station] must be a table" in problems
    assert "radio.serial: id and name must be non-empty text" in problems
    assert "audio.input must be { id = ..., name = ... }" in problems
    assert "audio.output must be { id = ..., name = ... }" in problems


def test_devices_are_found_by_id_then_by_a_unique_name() -> None:
    present = [
        Device("usb-1-2", "IC-7300"),
        Device("usb-1-3", "USB Audio"),
        Device("usb-1-4", "USB Audio"),
    ]
    assert resolve(DeviceRef("usb-1-2", "IC-7300"), present) == present[0]
    assert (
        resolve(DeviceRef("COM7", "IC-7300"), present) == present[0]
    )  # renumbered: one has the name
    with pytest.raises(DeviceError, match="2 devices are named"):
        resolve(DeviceRef("COM9", "USB Audio"), present)  # never a guess between two
    with pytest.raises(DeviceError, match="not present"):
        resolve(DeviceRef("COM9", "FT-991A"), present)
    with pytest.raises(DeviceError, match="not present"):
        resolve(DeviceRef("COM9"), present)


def test_the_api_section(tmp_path: Path) -> None:
    base = '[station]\ncallsign = "SV1TEU"\n[radio]\nkind = "sim"\n[store]\npath = "s.db"\n'
    c = load_config(
        write(
            tmp_path,
            base
            + '[api]\nlisten = "::1"\nport = 9000\nsubmissions_per_minute = 5\nmax_queued = 7\n',
        )
    )
    assert (c.api.listen, c.api.port, c.api.submissions_per_minute, c.api.max_queued) == (
        "::1",
        9000,
        5,
        7,
    )
    for listen in ("localhost", "0.0.0.0"):  # a certificate is optional (decision 0146)
        c = load_config(write(tmp_path, base + f'[api]\nlisten = "{listen}"\n'))
        assert (c.api.listen, c.api.tls_cert) == (listen, None)


@pytest.mark.skipif(sys.platform != "win32", reason="drive letters exist only on Windows")
def test_on_windows_a_rooted_path_without_a_drive_uses_the_station_files_drive(
    tmp_path: Path,
) -> None:
    # "/var/log/gateway.log" is absolute on Linux but has no drive on Windows,
    # so it is taken on the drive of the station file, as Windows itself reads it.
    text = '[station]\ncallsign = "SV1TEU"\n[radio]\nkind = "sim"\n[store]\npath = "s.db"\n'
    c = load_config(write(tmp_path, text + '[log]\npath = "/var/log/gateway.log"\n'))
    assert c.log.path == Path(tmp_path.resolve().drive + "/var/log/gateway.log")


def tuner(tmp_path: Path, section: str) -> str:
    text = FULL.replace("@LOG@", (tmp_path / "g.log").resolve().as_posix())
    return text.replace('kind = "none"\ntune_on_new_frequency = false', section)


def test_a_builtin_tuner_and_a_file_that_still_lists_its_bands(tmp_path: Path) -> None:
    # Decision 0119: a tune goes where the operator asks; the old list, whatever is in
    # it, neither limits a tune nor stops the gateway, and is said once in the log.
    c = load_config(write(tmp_path, tuner(tmp_path, 'kind = "builtin"')))
    assert c.tuner.kind == "builtin" and c.notes == ()
    for bands in ("[[7000000, 7200000]]", "[]", '"20m"'):
        c = load_config(write(tmp_path, tuner(tmp_path, f'kind = "builtin"\nbands = {bands}')))
        assert c.tuner.kind == "builtin"
        assert len(c.notes) == 1 and "tuner.bands has no effect any more" in c.notes[0]


def test_a_tune_needs_a_tuner_hamlib_can_start_and_the_station_files_leave(
    tmp_path: Path,
) -> None:
    # Decision 0134: the button is the permission, unless the file takes it away.
    for section, allowed in (("", True), ('kind = "builtin"', True), ('kind = "none"', False)):
        c = load_config(write(tmp_path, tuner(tmp_path, section)))
        for can_tune in (True, False):
            policy = station_policy(c, can_tune)
            assert (TUNE_CARRIER in policy.authorized) == (allowed and can_tune)


def test_tuner_settings_the_gateway_cannot_honour_are_refused(tmp_path: Path) -> None:
    # Decisions 0079 and 0090: a setting that would look active and do nothing is
    # refused, naming why: an external tuner or automatic tuning.
    for section, why in (
        ('kind = "external"', 'tuner.kind "external" is not supported'),
        ("tune_on_new_frequency = true", "only on the operator's request"),
    ):
        with pytest.raises(ConfigError, match=why):
            load_config(write(tmp_path, tuner(tmp_path, section)))
    sim = '[station]\ncallsign = "SV1TEU"\n[radio]\nkind = "sim"\n[store]\npath = "s.db"\n'
    sim += '[tuner]\nkind = "builtin"\n'
    with pytest.raises(ConfigError, match="needs a radio reached through rigctld"):
        load_config(write(tmp_path, sim))


def test_a_modem_transmits_nowhere_until_the_operator_chose(tmp_path: Path) -> None:
    # Decision 0119. The file names no frequency, and nothing answers calls by itself
    # unless the operator says so.
    text = tuner(tmp_path, 'kind = "none"')
    assert load_config(write(tmp_path, text)).modem.kind == "none"
    c = load_config(write(tmp_path, text + '[modem]\nkind = "datac"\n'))
    assert c.modem.kind == "datac" and not c.modem.accept_calls
    assert c.modem.radio_mode == "auto"
    policy = station_policy(c)
    assert policy.authorized == {STATION_CHANNEL} and policy.listen_ms == 300
    assert not policy.in_band(STATION_CHANNEL, 14_100_000, (650, 2_350))
    c = load_config(write(tmp_path, text + '[modem]\nkind = "datac"\naccept_calls = true\n'))
    assert c.modem.accept_calls
    c = load_config(write(tmp_path, text + '[modem]\nkind = "datac"\nradio_mode = "keep"\n'))
    assert c.modem.radio_mode == "keep"
    with pytest.raises(ConfigError, match="modem.radio_mode must be one of"):
        load_config(write(tmp_path, text + '[modem]\nkind = "datac"\nradio_mode = "FM"\n'))


def test_a_modem_the_station_file_cannot_give_is_refused(tmp_path: Path) -> None:
    text = tuner(tmp_path, 'kind = "none"')
    for section, why in (
        ('kind = "ardop"', "modem.kind must be one of"),
        ('kind = "datac"\nbands = [[1, 2]]', "unknown key modem.bands"),
        ('kind = "datac"\nlevel = 3', "unknown key modem.level"),
    ):
        with pytest.raises(ConfigError, match=why):
            load_config(write(tmp_path, text + f"[modem]\n{section}\n"))
    short = text.replace("max_key_down_s = 20", "max_key_down_s = 16")
    assert short != text
    with pytest.raises(ConfigError, match="max_key_down_s must be at least 17 with a modem"):
        load_config(write(tmp_path, short + '[modem]\nkind = "datac"\n'))
    sim = '[station]\ncallsign = "SV1TEU"\n[radio]\nkind = "sim"\n[store]\npath = "s.db"\n'
    with pytest.raises(ConfigError, match="rigctld.*audio.input and audio.output"):
        load_config(write(tmp_path, sim + '[modem]\nkind = "datac"\n'))


RIGCTLD = """
[station]
callsign = "SV1TEU"
[store]
path = "s.db"
[radio]
kind = "rigctld"
serial = { id = "/dev/serial/by-id/usb-R-1-if00", name = "R-1" }
"""


def test_a_profile_supplies_the_hamlib_model_ptt_and_duty_fraction(tmp_path: Path) -> None:
    # Spec 13.3: the duty-cycle fraction per radio profile, unless the file sets one.
    profile = parse_profile(
        "example-r1",
        {
            "name": "Example R-1",
            "hamlib_model": 1234,
            "ptt": "rts",
            "turnaround_ms": 250,
            "duty_fraction": 0.3,
            "verified_by": [],
        },
    )
    c = load_config(write(tmp_path, RIGCTLD + 'model = "example-r1"\n'), {"example-r1": profile})
    assert (c.radio.profile, c.radio.hamlib_model, c.radio.ptt) == (profile, 1234, "rts")
    assert c.limits.duty_fraction == 0.3
    shipped = load_config(write(tmp_path, RIGCTLD + 'model = "icom-ic705"\n'))
    assert (shipped.radio.hamlib_model, shipped.radio.serial_speed) == (3085, None)
    g90 = load_config(write(tmp_path, RIGCTLD + 'model = "xiegu-g90"\n'))
    assert (g90.radio.hamlib_model, g90.radio.ptt, g90.radio.serial_speed) == (3088, "rts", 19200)
    assert g90.limits.duty_fraction == 0.3
    faster = load_config(
        write(tmp_path, RIGCTLD + 'model = "yaesu-ft710"\nserial_speed = 115200\n')
    )
    assert faster.radio.serial_speed == 115200  # the file's rate over the profile's


def test_a_radio_without_a_profile_names_its_hamlib_model_and_ptt(tmp_path: Path) -> None:
    c = load_config(write(tmp_path, RIGCTLD + 'hamlib_model = 2037\nptt = "dtr"\n'))
    assert (c.radio.model, c.radio.profile, c.radio.hamlib_model, c.radio.ptt) == (
        None,
        None,
        2037,
        "dtr",
    )
    assert c.limits.duty_fraction == 0.5 and c.radio.serial_speed is None
    with pytest.raises(ConfigError, match="radio.ptt is required for a radio without a profile"):
        load_config(write(tmp_path, RIGCTLD + "hamlib_model = 2037\n"))


def test_radio_model_problems(tmp_path: Path) -> None:
    cases = {
        'model = "Icom IC-7300"': "radio.model 'Icom IC-7300' is not a radio profile (elecraft-k3",
        'model = "icom-ic7300"\nhamlib_model = 3073': "write one, a profile or a Hamlib model",
        'hamlib_model = 0\nptt = "cat"': "radio.hamlib_model must be a Hamlib model number",
        'model = "xiegu-g90"\nserial_speed = 19201': "radio.serial_speed must be one of",
        "": "radio.model is required for a rigctld radio",
    }
    for extra, expected in cases.items():
        with pytest.raises(ConfigError) as caught:
            load_config(write(tmp_path, RIGCTLD + extra + "\n"))
        assert any(expected in p for p in caught.value.problems), (extra, caught.value.problems)
    sim = '[station]\ncallsign = "QD1ABC"\n[radio]\nkind = "sim"\nhamlib_model = 1\n'
    with pytest.raises(ConfigError, match="radio.hamlib_model is only for a rigctld radio"):
        load_config(write(tmp_path, sim + '[store]\npath = "s.db"\n'))


def test_profiles_that_cannot_be_read_stop_the_gateway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken() -> None:
        raise ProfileError(["icom-ic7300: cannot be read in full"])

    monkeypatch.setattr("pyrsos.gateway.config.load_profiles", broken)
    with pytest.raises(ConfigError, match="the radio profiles cannot be read"):
        load_config(write(tmp_path, RIGCTLD + 'model = "icom-ic7300"\n'))


def test_qsy_is_off_until_the_operator_turns_it_on(tmp_path: Path) -> None:
    # Decision 0133. Its ranges say where another station may ask this one to go.
    text = tuner(tmp_path, 'kind = "none"') + '[modem]\nkind = "datac"\n'
    assert not load_config(write(tmp_path, text)).modem.qsy
    c = load_config(write(tmp_path, text + "qsy = true\n"))
    assert c.modem.qsy and c.modem.qsy_ranges == ()
    c = load_config(write(tmp_path, text + "qsy = true\nqsy_ranges = [[14110000, 14120000]]\n"))
    assert c.modem.qsy_ranges == ((14_110_000, 14_120_000),)
    for wrong in ("7", "[[1]]", "[[2, 1]]", '[["a", 3]]', "[[true, 3]]", "[1, 2]"):
        with pytest.raises(ConfigError, match=r"modem.qsy_ranges must be a list of"):
            load_config(write(tmp_path, text + f"qsy = true\nqsy_ranges = {wrong}\n"))
    with pytest.raises(ConfigError, match=r"no effect without modem.qsy"):
        load_config(write(tmp_path, text + "qsy_ranges = [[14110000, 14120000]]\n"))


def test_an_empty_callsign_is_an_error(tmp_path: Path) -> None:
    text = '[station]\ncallsign = ""\n[radio]\nkind = "sim"\n[store]\npath = "g.sqlite3"\n'
    with pytest.raises(ConfigError, match="station.callsign '' is not a valid wire callsign"):
        load_config(write(tmp_path, text))
