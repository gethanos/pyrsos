# SPDX-License-Identifier: AGPL-3.0-or-later
"""CI gate 8 (Guide 7.4): every commit carries a DCO sign-off (CONTRIBUTING.md).

A commit passes when its message has at least one well-formed
``Signed-off-by: Name <email>`` trailer line. Merge commits made by the
hosting platform are skipped; their parents are checked on their own.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass

SIGNOFF_RE = re.compile(r"^Signed-off-by: \S.*? <[^<>@\s]+@[^<>@\s]+>\s*$")


@dataclass(frozen=True, slots=True)
class Commit:
    sha: str
    parents: int
    subject: str
    message: str


def has_signoff(message: str) -> bool:
    return any(SIGNOFF_RE.match(line) for line in message.splitlines())


def parse_log(raw: str) -> list[Commit]:
    commits = []
    for record in raw.split("\x1e"):
        record = record.strip("\n")
        if not record:
            continue
        sha, parents, message = record.split("\x00", 2)
        subject = message.splitlines()[0] if message else ""
        commits.append(Commit(sha, len(parents.split()), subject, message))
    return commits


def failures(commits: Sequence[Commit]) -> list[str]:
    return [
        f"{c.sha[:12]} {c.subject!r} has no 'Signed-off-by: Name <email>' line (git commit -s)"
        for c in commits
        if c.parents < 2 and not has_signoff(c.message)
    ]


def git_log(rev_range: Sequence[str]) -> str:
    out = subprocess.run(
        ["git", "log", "--format=%H%x00%P%x00%B%x1e", *rev_range],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return out.stdout


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="DCO sign-off gate (Guide 7.4, gate 8)")
    ap.add_argument("revisions", nargs="+", help="git log revisions, e.g. BASE..HEAD")
    args = ap.parse_args(argv)
    commits = parse_log(git_log(args.revisions))
    errors = failures(commits)
    print(f"DCO gate: {len(commits)} commit(s) checked, {len(errors)} without sign-off.")
    for e in errors:
        print(f"::error::{e}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
