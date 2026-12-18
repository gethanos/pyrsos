# SPDX-License-Identifier: AGPL-3.0-or-later
"""Frame captures as JSON Lines, ``.pyrcap`` (Guide 2, 7.2; T2.5, T6.1, T6.2).

A capture starts with a header line and has one record per frame a station
sent or received, missed because it was transmitting (``deaf``), or lost to
overlapping arrivals (``collided``, with the senders it overlapped), and one
record each time a station retunes (``tune``, with the dial and settle time):

    {"pyrcap": 2, "seed": 7, "profile": "8001/1"}
    {"t": 600, "station": "A", "clock": 600, "dir": "tx", "mode": 0, "frame": "01"}
    {"t": 1450, "station": "B", "clock": 1451, "dir": "rx", "mode": 0, "from": "A", "frame": "01"}
    {"t": 2450, "station": "B", "clock": 2451, "dir": "collided", "mode": 0, "from": "A",
     "with": ["C"], "frame": "01"}

Version 2 added ``collided`` and ``tune`` (decisions 0097, 0099); version 1
captures still read, and keep their version when written again.

``t`` is true time and exists only in simulator captures; ``clock`` is the
station's own clock, the only time a field capture has. Keys are written
sorted and without spaces, so the same run always gives the same bytes.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FORMAT_VERSION = 2
_DIRECTIONS = {1: ("tx", "rx", "deaf"), 2: ("tx", "rx", "deaf", "collided", "tune")}


@dataclass(slots=True)
class Capture:
    header: dict[str, Any] = field(default_factory=dict)
    records: list[dict[str, Any]] = field(default_factory=list)
    version: int = FORMAT_VERSION

    def add(self, **record: Any) -> None:
        self.records.append(record)

    def dumps(self) -> str:
        lines = [{"pyrcap": self.version, **self.header}, *self.records]
        return "".join(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n" for r in lines)

    def write(self, path: Path) -> None:
        path.write_text(self.dumps(), encoding="utf-8")

    def for_station(self, station: str) -> list[dict[str, Any]]:
        return [r for r in self.records if r["station"] == station]


def loads(text: str) -> Capture:
    """Parses a capture; raises ValueError for anything that is not one."""
    lines = [json.loads(line) for line in text.splitlines() if line.strip()]
    version = lines[0].get("pyrcap") if lines else None
    if version not in _DIRECTIONS:
        raise ValueError("not a pyrcap version 1 or 2 capture")
    header = {k: v for k, v in lines[0].items() if k != "pyrcap"}
    for record in lines[1:]:
        if record.get("dir") not in _DIRECTIONS[version] or "station" not in record:
            raise ValueError(f"not a capture record: {record}")
    return Capture(header, lines[1:], version)


def load(path: Path) -> Capture:
    return loads(path.read_text(encoding="utf-8"))
