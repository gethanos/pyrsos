# SPDX-License-Identifier: AGPL-3.0-or-later
"""The station file and device resolution (Guide 4.1; decisions 0018, 0052; T5.4)."""

import sys
from pathlib import Path

import pytest

from pyrsos.gateway.config import ConfigError, load_config
from pyrsos.gateway.devices import Device, DeviceError, DeviceRef, resolve

FULL = """
[station]
callsign = "SV1TEU"

[radio]
kind = "rigctld"
model = "Icom IC-7300"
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
    assert c.callsign == "SV1TEU" and c.radio.model == "Icom IC-7300"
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
    assert (c.limits.duty_fraction, c.im_max_text, c.tuner.kind) == (0.5, 4096, "none")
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
    assert load_config(write(tmp_path, base + '[api]\nlisten = "localhost"\n')).api.tls_cert is None
    with pytest.raises(ConfigError, match="not local"):
        load_config(write(tmp_path, base + '[api]\nlisten = "gateway.example.org"\n'))


@pytest.mark.skipif(sys.platform != "win32", reason="drive letters exist only on Windows")
def test_on_windows_a_rooted_path_without_a_drive_uses_the_station_files_drive(
    tmp_path: Path,
) -> None:
    # "/var/log/gateway.log" is absolute on Linux but has no drive on Windows,
    # so it is taken on the drive of the station file, as Windows itself reads it.
    text = '[station]\ncallsign = "SV1TEU"\n[radio]\nkind = "sim"\n[store]\npath = "s.db"\n'
    c = load_config(write(tmp_path, text + '[log]\npath = "/var/log/gateway.log"\n'))
    assert c.log.path == Path(tmp_path.resolve().drive + "/var/log/gateway.log")


def test_tuner_settings_are_refused_until_tuner_control_exists(tmp_path: Path) -> None:
    # Finding 48, decision 0079: a tuner setting that would look active and do
    # nothing is refused, naming what to write instead.
    for tuner in ('kind = "builtin"', 'kind = "external"', "tune_on_new_frequency = true"):
        text = FULL.replace("@LOG@", (tmp_path / "g.log").resolve().as_posix())
        text = text.replace('kind = "none"\ntune_on_new_frequency = false', tuner)
        with pytest.raises(ConfigError, match="tuner control is not available yet"):
            load_config(write(tmp_path, text))
