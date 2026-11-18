# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read sections and pipe tables out of the specification Markdown, for tests."""

import re
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "docs" / "spec" / "pyrsos-spec-v1.0.md"


def spec_text() -> str:
    return SPEC.read_text(encoding="utf-8")


def section(text: str, heading: str, *, with_heading: bool = False) -> str:
    """Body of the Markdown section whose heading starts with ``heading``."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(#+) (.*)$", line)
        if m and m.group(2).startswith(heading):
            level = len(m.group(1))
            body = [m.group(2)] if with_heading else []
            for nxt in lines[i + 1 :]:
                n = re.match(r"^(#+) ", nxt)
                if n and len(n.group(1)) <= level:
                    break
                body.append(nxt)
            return "\n".join(body)
    raise AssertionError(f"section {heading!r} not found")


def tables(body: str) -> Iterator[list[dict[str, str]]]:
    """Pipe tables of a section as lists of {header: cell} rows."""
    block: list[str] = []
    for line in [*body.splitlines(), ""]:
        if line.startswith("|"):
            block.append(line)
            continue
        if len(block) >= 2:
            split = [[c.strip() for c in row.strip("|").split("|")] for row in block]
            header = split[0]
            yield [dict(zip(header, row, strict=True)) for row in split[2:]]
        block = []


def table(text: str, heading: str, n: int = 0) -> list[dict[str, str]]:
    return list(tables(section(text, heading)))[n]
