# SPDX-License-Identifier: AGPL-3.0-or-later
"""Gateway logging and safe start-up (spec 13.3; decisions 0018, 0052; T5.4)."""

import asyncio
import json
import logging
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from pyrsos.gateway import startup
from pyrsos.gateway.config import GatewayConfig, LogConfig
from pyrsos.gateway.logs import FaultLog, build_info, setup_logging
from pyrsos.gateway.radio.rigctld import RadioAbsent
from pyrsos.gateway.startup import Started, StartupError
from pyrsos.gateway.txcontrol.sim import SimRadio


def start(path: Any, open_radio: Any, *args: Any, **kwargs: Any) -> Started:
    """Start-up with a radio opener that answers at once, as a simulated radio does."""

    async def opening(config: Any) -> Any:
        return open_radio(config)

    return asyncio.run(startup.start(path, opening, *args, **kwargs))


def release_ptt(radio: Any) -> str | None:
    return asyncio.run(startup.release_ptt(radio))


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

    def release(self) -> None:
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


def test_a_git_that_does_not_answer_does_not_stop_the_gateway(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def hangs(command: list[str], **options: Any) -> None:
        raise subprocess.TimeoutExpired(command, options["timeout"])

    monkeypatch.delenv("PYRSOS_COMMIT", raising=False)
    monkeypatch.setattr(subprocess, "run", hangs)
    assert build_info()[1] == "unknown"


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


def test_a_radio_that_is_not_connected_does_not_stop_the_gateway(tmp_path: Path) -> None:
    # Decision 0180: nothing to release PTT on, and nothing read as released.
    def absent(config: GatewayConfig) -> SimRadio:
        raise RadioAbsent("the radio is not connected: /dev/radio is not there")

    started = start(station_file(tmp_path), absent, Clock(), to_stderr=False)
    assert started.radio is None and started.inhibited == "radio_absent"
    assert "is not connected" in started.faults.active["radio"][1]
    log = (tmp_path / "gw.log").read_text()
    assert "released" not in log and "transmission inhibited" in log
    started.store.close()


def test_start_up_cancelled_closes_the_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Cancelled while the radio opens, or during the PTT readback (Ctrl-C at
    # start-up): the store it opened is closed.
    stores: list[Any] = []

    class Recorded(startup.Store):
        closed = False

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            stores.append(self)

        def close(self) -> None:
            self.closed = True
            super().close()

    class Deaf(SimRadio):
        async def released(self) -> bool:
            await asyncio.Event().wait()
            return True

    async def opening(config: Any) -> Any:
        await asyncio.Event().wait()

    async def opened(config: Any) -> Any:
        return Deaf()

    monkeypatch.setattr(startup, "Store", Recorded)

    async def go(opener: Any) -> None:
        task = asyncio.ensure_future(
            startup.start(station_file(tmp_path), opener, Clock(), to_stderr=False)
        )
        while not stores or stores[-1].closed:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    for opener in (opening, opened):
        asyncio.run(go(opener))
        assert stores[-1].closed
    assert len(stores) == 2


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


# ------------------------------------------- hardware that fails (decision 0070)


@dataclass
class FailingRadio:
    """A radio whose commands and read-backs can each raise, as a serial link
    that drops in the middle of start-up does."""

    keyed_now: bool = True
    unkey_fails: bool = False
    hard_fails: bool = False
    hard_works: bool = True
    readback_fails: bool = False
    health_fails: bool = False
    calls: list[str] = field(default_factory=list)

    @property
    def keyed(self) -> bool:
        return self.keyed_now

    async def key(self) -> None:
        self.keyed_now = True

    async def released(self) -> bool:
        self.calls.append("read")
        if self.readback_fails:
            raise OSError("read-back: device not responding")
        return not self.keyed_now

    @property
    def healthy(self) -> bool:
        if self.health_fails:
            raise OSError("CAT: timeout")
        return True

    async def unkey(self) -> None:
        self.calls.append("unkey")
        if self.unkey_fails:
            raise OSError("unkey: broken pipe")
        self.keyed_now = False

    def release(self) -> None:
        self.calls.append("hard")
        if self.hard_fails:
            raise OSError("RTS line: device gone")
        if self.hard_works:
            self.keyed_now = False


def test_a_failing_release_command_still_tries_the_direct_path() -> None:
    radio = FailingRadio(unkey_fails=True)
    assert release_ptt(radio) is None and radio.calls == ["unkey", "hard", "read"]
    assert not radio.keyed_now  # released, and read back as released


def test_ptt_is_never_released_by_default() -> None:
    # Every way the hardware can fail ends in a fault, never in None.
    assert release_ptt(FailingRadio(unkey_fails=True, hard_fails=True)) == "ptt_stuck"
    assert release_ptt(FailingRadio(readback_fails=True)) == "ptt_unverified"
    unreadable = FailingRadio(readback_fails=True)
    release_ptt(unreadable)
    assert unreadable.calls == ["unkey", "read", "hard", "read"]  # the direct path was tried
    assert release_ptt(FailingRadio(unkey_fails=True, hard_fails=True, readback_fails=True)) == (
        "ptt_unverified"
    )
    assert release_ptt(FailingRadio(unkey_fails=True, hard_works=False)) == "ptt_stuck"


def test_start_up_survives_failing_hardware_inhibited(tmp_path: Path) -> None:
    cases = [
        (FailingRadio(unkey_fails=True, hard_fails=True, readback_fails=True), "ptt_unverified"),
        (FailingRadio(unkey_fails=True, hard_fails=True), "ptt_stuck"),
        (FailingRadio(health_fails=True), "radio_check"),
    ]
    for radio, why in cases:
        started = start(station_file(tmp_path), lambda c, r=radio: r, Clock(), to_stderr=False)
        assert started.inhibited == why and "radio" in started.faults.active
        started.store.close()
    log = (tmp_path / "gw.log").read_text()
    assert "PTT release cannot be verified; transmission inhibited" in log
    assert "PTT release command failed" in log and "direct PTT release failed" in log


def test_a_terminal_that_takes_no_output_holds_nothing_up() -> None:
    # Decision 0157: text selected in Windows' terminal, or Ctrl-S in others. The pipe that
    # nobody reads stands for it: it is full after some lines.
    program = (
        "import logging, sys, time\n"
        "from pyrsos.gateway.config import LogConfig\n"
        "from pyrsos.gateway.logs import setup_logging\n"
        "log = setup_logging(LogConfig())\n"
        "for n in range(5000): log.info('line %d, %s', n, 'x' * 100)\n"
        "logging.getLogger('asyncio').warning('and what others log')\n"
        "print('not held up', flush=True)\n"
    )
    with subprocess.Popen(
        [sys.executable, "-c", program], stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ) as p:
        try:
            assert p.wait(30) == 0
            assert p.stdout is not None and p.stdout.read().strip() == b"not held up"
        finally:
            p.kill()


def test_the_terminal_shows_the_log_and_what_others_log() -> None:
    program = (
        "import logging\n"
        "from pyrsos.gateway.config import LogConfig\n"
        "from pyrsos.gateway.logs import setup_logging\n"
        "setup_logging(LogConfig()); log = setup_logging(LogConfig())\n"
        "log.info('Γειά')\n"
        "logging.getLogger('uvicorn.error').warning('from the web server')\n"
    )
    done = subprocess.run([sys.executable, "-c", program], capture_output=True, timeout=30)
    shown = done.stderr.decode().splitlines()
    assert done.returncode == 0 and len(shown) == 4  # each once
    assert shown[2].endswith("Γειά") and shown[3].endswith("from the web server")
