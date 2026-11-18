# SPDX-License-Identifier: AGPL-3.0-or-later
"""Repository conventions of Guide 5.1 that a linter does not check."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PY_FILES = sorted(
    p
    for d in ("src", "tools", "tests")
    for p in (ROOT / d).rglob("*.py")
    if "__pycache__" not in p.parts
)


@pytest.mark.parametrize("path", PY_FILES, ids=lambda p: str(p.relative_to(ROOT)))
def test_python_files_start_with_spdx_header(path: Path) -> None:
    first = path.read_text(encoding="utf-8").splitlines()[0]
    assert first == "# SPDX-License-Identifier: AGPL-3.0-or-later"
