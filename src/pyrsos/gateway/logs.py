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

import contextlib
import json
import logging
import logging.handlers
import os
import queue
import subprocess
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path

from pyrsos.gateway import packaged
from pyrsos.gateway.config import LogConfig

LOGGER = "pyrsos.gateway"
CONSOLE_LINES = 1_000  # kept for a terminal that takes nothing at the moment
FLUSH_S = 1.0


def build_info() -> tuple[str, str]:
    """(version, commit). The commit comes from PYRSOS_COMMIT when set, else from
    the installation (``packaged.py``), else from git when running from a checkout,
    else "unknown"."""
    try:
        version = metadata.version("pyrsos")
    except metadata.PackageNotFoundError:
        version = "unknown"
    commit = os.environ.get("PYRSOS_COMMIT", "") or packaged.commit() or ""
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


class ConsoleHandler(logging.Handler):
    """Writes to the terminal on a thread of its own. A terminal can stop taking output for
    as long as its user likes: Windows' does while text is selected in it, which a click
    starts, others after Ctrl-S. The event loop releases PTT, so it never waits for one
    (decision 0157). What does not fit meanwhile is dropped, and said afterwards."""

    def __init__(self, fd: int, keep: int = CONSOLE_LINES) -> None:
        super().__init__()
        # Unbuffered: a thread that waits in here holds nothing the program's end needs.
        self._out = open(fd, "wb", buffering=0, closefd=False)  # noqa: SIM115
        self._lines: queue.Queue[str] = queue.Queue(keep)
        self._dropped = 0
        threading.Thread(target=self._write, name="terminal", daemon=True).start()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._lines.put_nowait(self.format(record))
        except queue.Full:
            self._dropped += 1
        except Exception:
            self.handleError(record)

    def flush(self) -> None:
        """Waits for what was logged, but not for a terminal that takes nothing."""
        written = self._lines.all_tasks_done
        with written:
            written.wait_for(lambda: not self._lines.unfinished_tasks, FLUSH_S)

    def _write(self) -> None:
        while True:
            text = self._lines.get()
            if self._dropped:
                text, self._dropped = f"{text}\n({self._dropped} lines left out)", 0
            left = memoryview((text + "\n").encode(errors="replace"))
            with contextlib.suppress(OSError, ValueError):  # the terminal is gone
                while left:
                    left = left[self._out.write(left) or 0 :]
            self._lines.task_done()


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
    everything_else = logging.getLogger()  # the web server's warnings, and asyncio's
    for handler in [h for h in everything_else.handlers if isinstance(h, ConsoleHandler)]:
        everything_else.removeHandler(handler)
    if to_stderr:
        console = ConsoleHandler(2)
        handlers.append(console)
        everything_else.addHandler(console)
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
