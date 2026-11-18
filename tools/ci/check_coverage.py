# SPDX-License-Identifier: AGPL-3.0-or-later
"""CI gate 6 (Guide 7.4): coverage thresholds per package and overall.

Reads the JSON report of coverage.py (``pytest --cov-report=json``). With branch
coverage enabled, a package's figure counts statements and branches together,
as coverage.py does. A package with nothing measurable yet passes trivially.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

# Guide 7.4 gate 6.
PACKAGE_MIN = {"codec": 95.0, "state": 95.0, "transport": 90.0, "apps": 90.0}
OVERALL_MIN = 80.0


@dataclass(slots=True)
class Tally:
    measured: int = 0
    covered: int = 0

    def add(self, summary: Mapping[str, object]) -> None:
        def n(key: str) -> int:
            v = summary.get(key, 0)
            return v if isinstance(v, int) else 0

        self.measured += n("num_statements") + n("num_branches")
        self.covered += n("covered_lines") + n("covered_branches")

    @property
    def percent(self) -> float | None:
        return None if self.measured == 0 else 100.0 * self.covered / self.measured


def package_of(path: str) -> str | None:
    """'src/pyrsos/codec/crc32c.py' -> 'codec'; files outside a subpackage -> None."""
    parts = PurePosixPath(path.replace("\\", "/")).parts
    if "pyrsos" not in parts:
        return None
    rest = parts[parts.index("pyrsos") + 1 :]
    return rest[0] if len(rest) > 1 else None


def evaluate(report: Mapping[str, object]) -> tuple[list[str], list[str]]:
    """Return (lines to print, failures)."""
    files = report.get("files")
    if not isinstance(files, dict):
        raise ValueError("coverage report has no 'files' object")
    overall = Tally()
    packages: dict[str, Tally] = {p: Tally() for p in PACKAGE_MIN}
    for path, entry in files.items():
        summary = entry.get("summary", {}) if isinstance(entry, dict) else {}
        overall.add(summary)
        pkg = package_of(path)
        if pkg in packages:
            packages[pkg].add(summary)

    lines: list[str] = []
    failures: list[str] = []

    def judge(name: str, tally: Tally, minimum: float) -> None:
        pct = tally.percent
        if pct is None:
            lines.append(f"{name:<10} n/a (nothing measured yet), minimum {minimum:.0f}%")
            return
        ok = pct >= minimum
        lines.append(f"{name:<10} {pct:6.2f}%  minimum {minimum:.0f}%  {'ok' if ok else 'FAIL'}")
        if not ok:
            failures.append(f"coverage of {name} is {pct:.2f}%, below {minimum:.0f}%")

    for pkg, minimum in PACKAGE_MIN.items():
        judge(pkg, packages[pkg], minimum)
    judge("overall", overall, OVERALL_MIN)
    return lines, failures


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Coverage gate (Guide 7.4, gate 6)")
    ap.add_argument("report", help="coverage.py JSON report")
    args = ap.parse_args(argv)
    with open(args.report, encoding="utf-8") as f:
        lines, failures = evaluate(json.load(f))
    print("\n".join(lines))
    for msg in failures:
        print(f"::error::{msg}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
