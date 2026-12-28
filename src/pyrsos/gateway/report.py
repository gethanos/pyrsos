# SPDX-License-Identifier: AGPL-3.0-or-later
"""One file to send after a test: the station's record and what it ran on (decision 0147).

    python -m pyrsos.gateway.report STATION_FILE

It changes no record, message or setting, and the gateway may go on running. No text of a
message, token, key or store goes into it."""

from __future__ import annotations

import argparse
import contextlib
import itertools
import platform
import re
import sys
import zipfile
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import IO

from pyrsos.gateway.clock import SystemClock
from pyrsos.gateway.config import ConfigError, GatewayConfig, load_config
from pyrsos.gateway.logs import build_info
from pyrsos.gateway.radio.hamlib import Hamlib, HamlibError
from pyrsos.gateway.record import record_path
from pyrsos.gateway.store import Store, StoreError, StoreFailed


def _hamlib() -> str:
    try:
        return Hamlib().version()
    except HamlibError as e:
        return str(e)


def about(config: GatewayConfig, hamlib: Callable[[], str] = _hamlib) -> str:
    """What the station runs on, and the settings that are in the store."""
    version, commit = build_info()
    lines = [
        f"station: {config.callsign}",
        f"Pyrsos: {version} (commit {commit})",
        f"Python: {platform.python_version()}",
        f"system: {platform.platform()}",
        f"Hamlib: {hamlib()}",
    ]
    if config.store_path.exists():
        try:
            lines += _kept(config.store_path)
        except (StoreError, StoreFailed) as e:  # it may be what the report is about
            lines.append(f"store: {e}")
    return "\n".join(lines) + "\n"


def _kept(path: Path) -> list[str]:
    with Store(path) as store:
        dial_hz, mode = store.working_frequency()
        transmit, receive = store.levels()
        return [
            f"frequency: {dial_hz} Hz, {mode}",
            f"narrow signals only: {store.narrow_only()}",
            f"transmit level: {_level(transmit, 'not checked')}",
            f"receive level: {_level(receive, 'set by the gateway')}",
        ]


def _level(percent: int | None, otherwise: str) -> str:
    return otherwise if percent is None else f"{percent} percent"


def files(config: GatewayConfig) -> Iterator[Path]:
    """The record and the log, each with its older parts."""
    for path in (record_path(config.store_path), config.log.path):
        if path is not None:
            older = re.compile(re.escape(path.name) + r"(\.\d+)?")  # as the handlers name them
            yield from sorted(
                p for p in path.parent.glob("*") if older.fullmatch(p.name) and p.is_file()
            )


def write(config: GatewayConfig, folder: Path, hamlib: Callable[[], str] = _hamlib) -> Path:
    assert config.source is not None
    when = SystemClock().utc_s()
    stamp = "" if when is None else datetime.fromtimestamp(when, UTC).strftime("-%Y%m%d-%H%M%S")
    name = f"pyrsos-report-{config.callsign.replace('/', '-')}{stamp}"
    runs_on = about(config, hamlib)
    path, out = _new_file(folder, name)
    try:
        with out, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("about.txt", runs_on)
            z.write(config.source, "station.toml")
            for file in files(config):
                z.write(file, file.name)
    except BaseException:  # half a report looks like a whole one
        path.unlink()
        raise
    return path


def _new_file(folder: Path, name: str) -> tuple[Path, IO[bytes]]:
    """A file that was not there: ``name``, or the first of its numbers that is free."""
    for number in itertools.count(1):
        path = folder / f"{name}{'' if number == 1 else f'-{number}'}.zip"
        with contextlib.suppress(FileExistsError):
            return path, path.open("xb")
    raise AssertionError("unreachable")


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="python -m pyrsos.gateway.report",
        description="Pack the station's record into one file, to send after a test.",
    )
    p.add_argument("station_file", nargs="?", default="station.toml")
    p.add_argument("--to", type=Path, help="the folder for it; default: the station file's")
    args = p.parse_args(argv)
    try:
        config = load_config(args.station_file)
        folder = args.to or Path(args.station_file).resolve().parent
        path = write(config, folder)
    except (ConfigError, OSError) as e:
        print(f"report: {e}", file=sys.stderr)
        return 1
    if not any(files(config)):
        print("There is no record yet: start the gateway once.", file=sys.stderr)
    print(path)
    print(
        "It says which frames the station sent and heard, when and how strong, with callsigns."
        "\nIt has the station file and the versions too."
        "\nNo text of a message and no token is in it.",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
