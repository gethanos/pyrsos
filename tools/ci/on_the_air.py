# SPDX-License-Identifier: AGPL-3.0-or-later
"""With which releases this code talks on the air, and whether a nightly build may go out
(decision 0167).

    python -m tools.ci.on_the_air           # is docs/registry/on-the-air.toml up to date?
    python -m tools.ci.on_the_air nightly   # is there a nightly build to publish?

The first exits non-zero when a file that defines what goes over the air has changed since
somebody last said whether the last release still understands it. The second prints
``publish=true`` or ``publish=false`` for GitHub's ``$GITHUB_OUTPUT``, and why on standard error.
Standard library only."""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
import tomllib
from collections.abc import Iterable, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
STATED = ROOT / "docs/registry/on-the-air.toml"
NIGHTLY = "nightly"  # the tag, which moves with each build

Version = tuple[int, ...]


def version(text: str) -> Version | None:
    found = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", text)
    return found and tuple(map(int, found.groups()))


def digest(path: Path) -> str:
    """The same for a checkout with Windows' ends of line."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def changed(stated: Path = STATED, root: Path = ROOT) -> list[str]:
    defined = tomllib.loads(stated.read_text("utf-8"))["defined_by"]
    return [name for name, sha256 in defined.items() if digest(root / name) != sha256]


def why_not(talks_with: str, head: str, tags: Iterable[tuple[str, str]]) -> str | None:
    """Why no nightly build goes out; None if one does. ``tags``: each with its commit."""
    commits = dict(tags)
    releases = {v: commit for tag, commit in commits.items() if (v := version(tag))}
    if not releases:
        return "there is no release yet"
    last = max(releases)
    needs = version(talks_with)
    if needs is None:
        raise ValueError(f"talks_with is not a version: {talks_with}")
    if needs > last:
        return (
            f"main talks with {talks_with} and later only, and the last release is"
            f" {'.'.join(map(str, last))}: what goes over the air has changed, so main needs a"
            " release"
        )
    if head in (releases[last], commits.get(NIGHTLY)):
        return "main has nothing newer than what can be downloaded"
    return None


def git(*command: str) -> str:
    done = subprocess.run(["git", *command], cwd=ROOT, check=True, stdout=subprocess.PIPE)
    return done.stdout.decode()


def main(argv: Sequence[str]) -> int:
    if files := changed():
        print(
            f"on the air: {', '.join(files)} changed. Does a station with the last release still"
            " understand this one, and this one it? If yes, put the new SHA-256 into"
            " docs/registry/on-the-air.toml; if not, name the next version as talks_with there"
            " too: main then needs a release (decision 0167). The new ones:",
            *(f'"{name}" = "{digest(ROOT / name)}"' for name in files),
            sep="\n",
            file=sys.stderr,
        )
        return 1
    if list(argv) == [NIGHTLY]:
        lines = git("tag", "--format=%(refname:short) %(objectname) %(*objectname)").splitlines()
        tags = [(name, commits[-1]) for name, *commits in map(str.split, lines)]
        talks_with = tomllib.loads(STATED.read_text("utf-8"))["talks_with"]
        reason = why_not(talks_with, git("rev-parse", "HEAD").strip(), tags)
        print(f"publish={'true' if reason is None else 'false'}")
        if reason is not None:
            print(f"::notice title=No nightly build::{reason}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
