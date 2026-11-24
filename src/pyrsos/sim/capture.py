# SPDX-License-Identifier: AGPL-3.0-or-later
"""Frame captures as JSON Lines, ``.pyrcap`` (Guide 2, 7.2; T2.5).

A capture starts with a header line and has one record per frame a station
sent or received, or missed because it was transmitting:

    {"pyrcap": 1, "seed": 7, "profile": "8001/1"}
    {"t": 600, "station": "A", "clock": 600, "dir": "tx", "mode": 0, "frame": "01"}
    {"t": 1450, "station": "B", "clock": 1451, "dir": "rx", "mode": 0, "from": "A", "frame": "01"}

``t`` is true time and exists only in simulator captures; ``clock`` is the
station's own clock, the only time a field capture has. Keys are written
sorted and without spaces, so the same run always gives the same bytes.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FORMAT_VERSION = 1


@dataclass(slots=True)
class Capture:
    header: dict[str, Any] = field(default_factory=dict)
    records: list[dict[str, Any]] = field(default_factory=list)

    def add(self, **record: Any) -> None:
        self.records.append(record)

    def dumps(self) -> str:
        lines = [{"pyrcap": FORMAT_VERSION, **self.header}, *self.records]
        return "".join(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n" for r in lines)

    def write(self, path: Path) -> None:
        path.write_text(self.dumps(), encoding="utf-8")

    def for_station(self, station: str) -> list[dict[str, Any]]:
        return [r for r in self.records if r["station"] == station]


def loads(text: str) -> Capture:
    """Parses a capture; raises ValueError for anything that is not one."""
    lines = [json.loads(line) for line in text.splitlines() if line.strip()]
    if not lines or lines[0].get("pyrcap") != FORMAT_VERSION:
        raise ValueError("not a pyrcap version 1 capture")
    header = {k: v for k, v in lines[0].items() if k != "pyrcap"}
    for record in lines[1:]:
        if record.get("dir") not in ("tx", "rx", "deaf") or "station" not in record:
            raise ValueError(f"not a capture record: {record}")
    return Capture(header, lines[1:])


def load(path: Path) -> Capture:
    return loads(path.read_text(encoding="utf-8"))
