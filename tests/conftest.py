# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared pytest configuration.

Conformance plugin (Guide 7.1, 7.4 gate 7): every test that proves a catalogue ID
is marked ``@pytest.mark.conformance("C01")``. With ``--conformance-report PATH``
the run writes which marked tests passed, for tools/ci/check_conformance.py.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from hypothesis import settings

# Hypothesis profiles (Guide 7.3). "default" is the CI budget; "nightly" runs
# the property tests longer. Decoder fuzz tests set their own case count from
# PYRSOS_FUZZ_EXAMPLES (tests/property/test_fuzz_decoders.py).
settings.register_profile("nightly", max_examples=10_000, deadline=None)

_ID_RE = re.compile(r"^[A-Z][0-9]{2}$")


class ConformanceRecorder:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.ids: dict[str, tuple[str, ...]] = {}
        self.outcome: dict[str, str] = {}

    def pytest_collection_modifyitems(self, items: list[pytest.Item]) -> None:
        for item in items:
            ids = conformance_ids(item)
            if ids:
                self.ids[item.nodeid] = ids

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if report.nodeid not in self.ids:
            return
        # Only the call phase can pass a test; a failed setup or teardown, a skip
        # or an xfail is never a pass, and a recorded failure is never overwritten.
        relevant = report.when == "call" or report.outcome != "passed"
        if relevant and self.outcome.get(report.nodeid) in (None, "passed"):
            passed = report.outcome == "passed" and not hasattr(report, "wasxfail")
            self.outcome[report.nodeid] = "passed" if passed else report.outcome

    def pytest_sessionfinish(self) -> None:
        tests = [
            {"nodeid": nodeid, "ids": list(ids), "outcome": self.outcome.get(nodeid, "not_run")}
            for nodeid, ids in sorted(self.ids.items())
        ]
        self.path.write_text(json.dumps({"tests": tests}, indent=2) + "\n", encoding="utf-8")


def conformance_ids(item: pytest.Item) -> tuple[str, ...]:
    ids = []
    for mark in item.iter_markers("conformance"):
        if len(mark.args) != 1 or mark.kwargs or not isinstance(mark.args[0], str):
            raise pytest.UsageError(f"{item.nodeid}: use @pytest.mark.conformance('C01')")
        cid = mark.args[0]
        if not _ID_RE.match(cid):
            raise pytest.UsageError(f"{item.nodeid}: bad conformance ID {cid!r}")
        ids.append(cid)
    return tuple(ids)


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--conformance-report",
        metavar="PATH",
        default=None,
        help="write conformance-marked test outcomes as JSON (Guide 7.4 gate 7)",
    )


def pytest_configure(config: pytest.Config) -> None:
    path = config.getoption("--conformance-report")
    if path:
        config.pluginmanager.register(ConformanceRecorder(Path(path)), "pyrsos-conformance")


@pytest.fixture(scope="session")
def spec() -> str:
    """Text of docs/spec/pyrsos-spec-v1.0.md."""
    from tests.spec_text import spec_text

    return spec_text()
