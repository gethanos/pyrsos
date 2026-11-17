# SPDX-License-Identifier: AGPL-3.0-or-later
"""CI gate 7 (Guide 7.4): conformance IDs of the enforced milestone have passing tests.

Inputs are the catalogue (tests/conformance/catalogue.toml, a copy of spec 14.4)
and the report that tests/conftest.py writes with ``--conformance-report``.
Every catalogue ID maps to exactly one named test (Guide 7), so the gate fails on:

- a test that names an ID the catalogue does not list;
- an ID claimed by more than one test;
- an ID required at the enforced milestone with no test, or whose test did not pass.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

ID_RE = re.compile(r"^[A-Z][0-9]{2}$")
MILESTONE_RE = re.compile(r"^M(0|[1-9][0-9]*)$")


@dataclass(frozen=True, slots=True)
class CatalogueEntry:
    milestone: int
    extension: str | None


@dataclass(frozen=True, slots=True)
class Catalogue:
    enforced_milestone: int
    claimed_extensions: frozenset[str]
    ids: Mapping[str, CatalogueEntry]

    def required(self) -> list[str]:
        """IDs that must have exactly one passing test right now, in catalogue order."""
        return [
            cid
            for cid, entry in self.ids.items()
            if entry.milestone <= self.enforced_milestone
            and (entry.extension is None or entry.extension in self.claimed_extensions)
        ]


@dataclass(frozen=True, slots=True)
class TestResult:
    nodeid: str
    ids: tuple[str, ...]
    outcome: str  # "passed" | "failed" | "skipped"


class CatalogueError(ValueError):
    pass


def parse_milestone(value: object, where: str) -> int:
    if not isinstance(value, str) or not MILESTONE_RE.match(value):
        raise CatalogueError(f"{where}: milestone must look like 'M3', got {value!r}")
    return int(value[1:])


def load_catalogue(data: Mapping[str, object]) -> Catalogue:
    enforced = parse_milestone(data.get("enforced_milestone"), "enforced_milestone")
    raw_ext = data.get("claimed_extensions", [])
    if not isinstance(raw_ext, list) or not all(isinstance(e, str) for e in raw_ext):
        raise CatalogueError("claimed_extensions must be a list of strings")
    raw_ids = data.get("ids")
    if not isinstance(raw_ids, dict) or not raw_ids:
        raise CatalogueError("[ids] table missing or empty")
    ids: dict[str, CatalogueEntry] = {}
    for cid, raw in raw_ids.items():
        if not ID_RE.match(cid):
            raise CatalogueError(f"{cid!r}: IDs look like 'C01'")
        if not isinstance(raw, dict):
            raise CatalogueError(f"{cid}: entry must be a table")
        ext = raw.get("extension")
        if ext is not None and not isinstance(ext, str):
            raise CatalogueError(f"{cid}: extension must be a string")
        ids[cid] = CatalogueEntry(parse_milestone(raw.get("milestone"), cid), ext)
    return Catalogue(enforced, frozenset(raw_ext), ids)


def load_report(data: Mapping[str, object]) -> list[TestResult]:
    tests = data.get("tests")
    if not isinstance(tests, list):
        raise ValueError("conformance report has no 'tests' list")
    results = []
    for t in tests:
        if not isinstance(t, dict):
            raise ValueError("conformance report entry must be an object")
        results.append(TestResult(str(t["nodeid"]), tuple(t["ids"]), str(t["outcome"])))
    return results


def check(catalogue: Catalogue, results: Sequence[TestResult]) -> list[str]:
    """Return the list of gate failures (empty means the gate is green)."""
    errors: list[str] = []
    by_id: dict[str, list[TestResult]] = {}
    for r in results:
        for cid in r.ids:
            if cid not in catalogue.ids:
                errors.append(f"{r.nodeid}: conformance ID {cid} is not in the catalogue")
            by_id.setdefault(cid, []).append(r)
    for cid, rs in sorted(by_id.items()):
        if len(rs) > 1:
            names = ", ".join(r.nodeid for r in rs)
            errors.append(f"{cid}: claimed by {len(rs)} tests, expected exactly one ({names})")
    for cid in catalogue.required():
        rs = by_id.get(cid, [])
        if not rs:
            errors.append(f"{cid}: required at M{catalogue.enforced_milestone} but has no test")
        elif len(rs) == 1 and rs[0].outcome != "passed":
            errors.append(f"{cid}: test {rs[0].nodeid} {rs[0].outcome}")
    return errors


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    ap.add_argument("--catalogue", type=Path, default=Path("tests/conformance/catalogue.toml"))
    ap.add_argument("--report", type=Path, required=True)
    args = ap.parse_args(argv)

    catalogue = load_catalogue(tomllib.loads(args.catalogue.read_text(encoding="utf-8")))
    results = load_report(json.loads(args.report.read_text(encoding="utf-8")))
    errors = check(catalogue, results)

    required = catalogue.required()
    covered = {cid for r in results if r.outcome == "passed" for cid in r.ids}
    print(
        f"Conformance gate: enforced milestone M{catalogue.enforced_milestone}, "
        f"{len(required)} required ID(s), {len(covered)} of {len(catalogue.ids)} "
        f"catalogue IDs have a passing test."
    )
    for e in errors:
        print(f"::error::{e}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
