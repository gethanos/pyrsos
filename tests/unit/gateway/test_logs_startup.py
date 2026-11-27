# SPDX-License-Identifier: AGPL-3.0-or-later
"""Gateway logging and safe start-up (spec 13.3; decisions 0018, 0052; T5.4)."""

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

import pytest

from pyrsos.gateway.config import GatewayConfig, LogConfig
from pyrsos.gateway.logs import FaultLog, build_info, setup_logging
from pyrsos.gateway.startup import StartupError, release_ptt, start
from pyrsos.gateway.txcontrol.sim import SimRadio


class Clock:
    def __init__(self) -> None:
        self.t = 0

    def __call__(self) -> int:
        return self.t


def station_file(tmp_path: Path, extra: str = "", json_logs: bool = False) -> Path:
    path = tmp_path / "station.toml"
    path.write_text(
        '[station]\ncallsign = "SV1TEU"\n[radio]\nkind = "sim"\n[store]\npath = "gw.sqlite3"\n'
        f'[log]\npath = "gw.log"\njson = {"true" if json_logs else "false"}\n' + extra,
        encoding="utf-8",
    )
    return path


# ------------------------------------------------------------------ logging


def test_the_first_line_names_version_and_commit_in_utc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYRSOS_COMMIT", "abc123def456")
    logger = setup_logging(LogConfig(tmp_path / "gw.log"), to_stderr=False)
    logger.info("second")
    first, second = (tmp_path / "gw.log").read_text().splitlines()[:2]
    version, commit = build_info()
    assert commit == "abc123def456"
    assert re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z INFO pyrsos\.gateway: "
        r"Pyrsos gateway .+ \(commit abc123def456\)",
        first,
    )
    assert second.endswith("second")


def test_json_lines_and_the_commit_from_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PYRSOS_COMMIT", raising=False)
    logger = setup_logging(LogConfig(tmp_path / "gw.log", json=True), to_stderr=False)
    try:
        raise ValueError("boom")
    except ValueError:
        logger.exception("failed")
    lines = [json.loads(line) for line in (tmp_path / "gw.log").read_text().splitlines()]
    assert lines[0]["commit"] != "" and lines[0]["version"]
    assert lines[0]["time"].endswith("Z") and lines[1]["exception"].startswith("Traceback")


def test_the_log_is_rotated_at_its_size_cap(tmp_path: Path) -> None:
    logger = setup_logging(
        LogConfig(tmp_path / "gw.log", max_bytes=65_536, backups=2), to_stderr=False
    )
    for n in range(3_000):
        logger.info("line %d %s", n, "x" * 60)
    files = sorted(p.name for p in tmp_path.iterdir())
    assert files == ["gw.log", "gw.log.1", "gw.log.2"]  # never more than the cap allows
    assert all((tmp_path / f).stat().st_size <= 65_536 + 200 for f in files)
    setup_logging(LogConfig(None), to_stderr=True)  # stderr only, closes the file handler


def test_a_persistent_fault_is_logged_once_and_its_duration_when_it_clears(
    caplog: pytest.LogCaptureFixture,
) -> None:
    clock = Clock()
    logger = logging.getLogger("pyrsos.test.faults")
    faults = FaultLog(logger, clock)
    with caplog.at_level(logging.INFO, logger="pyrsos.test.faults"):
        for _ in range(50):  # every retry reports it again
            faults.fault("radio", "CAT does not answer")
            clock.t += 1_000
        faults.clear("radio")
        faults.clear("radio")  # nothing more to clear
    messages = [r.getMessage() for r in caplog.records]
    assert messages == [
        "radio fault: CAT does not answer",
        "radio fault cleared after 50.0 s: CAT does not answer",
    ]


# ------------------------------------------------------------------ start-up


@dataclass
class StuckRadio(SimRadio):
    welded: bool = False  # not even the direct path releases it

    def hard_release(self) -> None:
        if not self.welded:
            self.keyed = False


def test_ptt_is_released_and_verified() -> None:
    assert release_ptt(SimRadio(keyed=True)) is None
    stuck = StuckRadio(keyed=True, stuck=True)  # the command fails, the direct path works
    assert release_ptt(stuck) is None and not stuck.keyed
    assert release_ptt(StuckRadio(keyed=True, stuck=True, welded=True)) == "ptt_stuck"


def test_a_bad_station_file_opens_nothing(tmp_path: Path) -> None:
    path = tmp_path / "station.toml"
    path.write_text(
        '[station]\ncallsign = "SV1TEU"\n[radio]\nkind = "sim"\n[store]\npath = "gw.sqlite3"\n'
        '[log]\npath = "gw.log"\ncolour = 1\n'
    )
    opened: list[GatewayConfig] = []
    with pytest.raises(StartupError, match="unknown key log.colour"):
        start(path, lambda c: opened.append(c) or SimRadio(), Clock(), to_stderr=False)  # type: ignore[func-returns-value]
    assert opened == []  # no radio
    assert not (tmp_path / "gw.sqlite3").exists() and not (tmp_path / "gw.log").exists()


def test_an_unusable_store_stops_before_the_radio(tmp_path: Path) -> None:
    (tmp_path / "gw.sqlite3").write_bytes(b"not a database" * 100)
    opened: list[GatewayConfig] = []
    with pytest.raises(StartupError, match="cannot open the store"):
        start(
            station_file(tmp_path),
            lambda c: opened.append(c) or SimRadio(),
            Clock(),
            to_stderr=False,
        )  # type: ignore[func-returns-value]
    assert opened == []


def test_a_radio_that_cannot_be_opened_stops_the_gateway(tmp_path: Path) -> None:
    def broken(config: GatewayConfig) -> SimRadio:
        raise OSError("no such device")

    with pytest.raises(StartupError, match="cannot open the radio: no such device"):
        start(station_file(tmp_path), broken, Clock(), to_stderr=False)


def test_start_up_in_order_and_what_inhibits_transmission(tmp_path: Path) -> None:
    good = start(station_file(tmp_path), lambda c: SimRadio(keyed=True), Clock(), to_stderr=False)
    assert good.inhibited is None and not good.radio.keyed
    log = (tmp_path / "gw.log").read_text()
    assert (
        log.index("Pyrsos gateway")
        < log.index("station SV1TEU")
        < log.index("PTT released and verified")
    )
    good.store.close()
    welded = start(
        station_file(tmp_path),
        lambda c: StuckRadio(keyed=True, stuck=True, welded=True),
        Clock(),
        to_stderr=False,
    )
    assert welded.inhibited == "ptt_stuck" and "radio" in welded.faults.active
    welded.store.close()
    deaf = start(
        station_file(tmp_path), lambda c: SimRadio(healthy=False), Clock(), to_stderr=False
    )
    assert deaf.inhibited == "radio_check"
    deaf.store.close()


def test_build_info_without_a_package_or_git(monkeypatch: pytest.MonkeyPatch) -> None:
    from importlib import metadata

    from pyrsos.gateway import logs

    def no_package(name: str) -> str:
        raise metadata.PackageNotFoundError(name)

    def no_git(*args: object, **kwargs: object) -> object:
        raise OSError("git not installed")

    monkeypatch.delenv("PYRSOS_COMMIT", raising=False)
    monkeypatch.setattr(logs.metadata, "version", no_package)
    monkeypatch.setattr(logs.subprocess, "run", no_git)
    assert build_info() == ("unknown", "unknown")


def _openssl(*args: str) -> None:
    import shutil
    import subprocess

    if shutil.which("openssl") is None:
        pytest.skip("openssl is not installed")
    subprocess.run(["openssl", *args], check=True, capture_output=True)


def test_the_api_tls_pair_is_loaded_before_anything_opens(tmp_path: Path) -> None:
    from pyrsos.gateway.startup import tls_context

    for name in ("a", "b"):
        _openssl(
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "2",
            "-subj",
            "/CN=gw",
            "-keyout",
            str(tmp_path / f"{name}.key"),
            "-out",
            str(tmp_path / f"{name}.pem"),
        )
    assert tls_context(tmp_path / "a.pem", tmp_path / "a.key").minimum_version.name == "TLSv1_2"
    tls = '\n[api]\nlisten = "0.0.0.0"\ntls_cert = "{cert}"\ntls_key = "{key}"\n'
    opened: list[GatewayConfig] = []

    def radio(c: GatewayConfig) -> SimRadio:
        opened.append(c)
        return SimRadio()

    for cert, key, problem in (
        ("a.pem", "missing.key", "No such file"),
        ("a.pem", "b.key", "cannot be used"),  # not a pair
        ("a.key", "a.key", "cannot be used"),  # not a certificate
    ):
        path = station_file(tmp_path, tls.format(cert=cert, key=key))
        with pytest.raises(StartupError, match=problem):
            start(path, radio, Clock(), to_stderr=False)
    assert opened == [] and not (tmp_path / "gw.sqlite3").exists()
    good = start(
        station_file(tmp_path, tls.format(cert="a.pem", key="a.key")),
        radio,
        Clock(),
        to_stderr=False,
    )
    assert good.inhibited is None
    good.store.close()
