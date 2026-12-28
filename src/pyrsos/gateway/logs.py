# SPDX-License-Identifier: AGPL-3.0-or-later
"""Gateway logging (decision 0018 point 2; T5.4).

- The first line names the version and the git commit.
- Timestamps are UTC, ISO 8601 with milliseconds.
- Optionally JSON Lines, one object per line.
- The log file is rotated when it reaches its size cap, keeping a set number
  of old files.
- A persistent fault (radio, audio, adapter) is logged once when it starts and
  once when it clears, with how long it lasted, never once per retry.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path

from pyrsos.gateway.config import LogConfig

LOGGER = "pyrsos.gateway"


def build_info() -> tuple[str, str]:
    """(version, commit). The commit comes from PYRSOS_COMMIT when set (a
    packaged build), else from git when running from a checkout, else
    "unknown"."""
    try:
        version = metadata.version("pyrsos")
    except metadata.PackageNotFoundError:
        version = "unknown"
    commit = os.environ.get("PYRSOS_COMMIT", "")
    if not commit:
        try:
            done = subprocess.run(
                ["git", "rev-parse", "--short=12", "HEAD"],
                cwd=Path(__file__).resolve().parent,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            commit = done.stdout.strip() if done.returncode == 0 else ""
        except (OSError, subprocess.TimeoutExpired):
            commit = ""
    return version, commit or "unknown"


class _UtcFormatter(logging.Formatter):
    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:  # noqa: N802
        t = datetime.fromtimestamp(record.created, UTC)
        return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(record.msecs):03d}Z"


class TextFormatter(_UtcFormatter):
    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")


class JsonFormatter(_UtcFormatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": self.formatTime(record),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        extra = getattr(record, "fields", None)
        if isinstance(extra, dict):
            entry.update(extra)
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, sort_keys=True)


def setup_logging(config: LogConfig, to_stderr: bool = True) -> logging.Logger:
    """Configures the gateway's logger and writes the first line."""
    logger = logging.getLogger(LOGGER)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    logger.setLevel(logging.INFO)
    logger.propagate = False
    formatter: logging.Formatter = JsonFormatter() if config.json else TextFormatter()
    handlers: list[logging.Handler] = []
    if config.path is not None:
        config.path.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(
            logging.handlers.RotatingFileHandler(
                config.path, maxBytes=config.max_bytes, backupCount=config.backups, encoding="utf-8"
            )
        )
    if to_stderr:
        handlers.append(logging.StreamHandler())
    for handler in handlers:
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    version, commit = build_info()
    logger.info(
        "Pyrsos gateway %s (commit %s)",
        version,
        commit,
        extra={"fields": {"version": version, "commit": commit}},
    )
    return logger


class FaultLog:
    """Logs each persistent fault once when it starts and once when it clears."""

    def __init__(self, logger: logging.Logger, monotonic_ms: Callable[[], int]) -> None:
        self.logger = logger
        self._now = monotonic_ms
        self.active: dict[str, tuple[int, str]] = {}  # kind -> (since, detail)
        # hear (kind, detail, None) when a fault starts, (kind, detail, seconds) when it clears
        self.listeners: list[Callable[[str, str, float | None], None]] = []

    def fault(self, kind: str, detail: str) -> None:
        """A fault is present now; repeated reports of it are not logged again."""
        if kind in self.active:
            return
        self.active[kind] = (self._now(), detail)
        for listener in self.listeners:
            listener(kind, detail, None)
        self.logger.warning(
            "%s fault: %s", kind, detail, extra={"fields": {"fault": kind, "state": "started"}}
        )

    def clear(self, kind: str) -> None:
        if kind not in self.active:
            return
        since, detail = self.active.pop(kind)
        seconds = (self._now() - since) / 1000
        for listener in self.listeners:
            listener(kind, detail, seconds)
        self.logger.info(
            "%s fault cleared after %.1f s: %s",
            kind,
            seconds,
            detail,
            extra={"fields": {"fault": kind, "state": "cleared", "duration_s": seconds}},
        )
