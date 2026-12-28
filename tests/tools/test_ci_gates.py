# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the CI gate scripts in tools/ci (Guide 7.4)."""

import json
import subprocess
import tomllib
from pathlib import Path

import pytest

from tools.ci import check_conformance as cc
from tools.ci import check_coverage as cov
from tools.ci import check_dco as dco

ROOT = Path(__file__).resolve().parents[2]
CATALOGUE = ROOT / "tests" / "conformance" / "catalogue.toml"


# --- gate 7: conformance -----------------------------------------------------


def catalogue(enforced: str = "M1", claimed: tuple[str, ...] = ()) -> cc.Catalogue:
    return cc.load_catalogue(
        {
            "enforced_milestone": enforced,
            "claimed_extensions": list(claimed),
            "ids": {
                "C01": {"milestone": "M1"},
                "S01": {"milestone": "M3"},
                "Q01": {"milestone": "M1", "extension": "qsy"},
            },
        }
    )


def result(nodeid: str, *ids: str, outcome: str = "passed") -> cc.TestResult:
    return cc.TestResult(nodeid, ids, outcome)


def test_repository_catalogue_matches_spec_14_4() -> None:
    data = tomllib.loads(CATALOGUE.read_text(encoding="utf-8"))
    cat = cc.load_catalogue(data)
    prefixes = {"C": 9, "A": 6, "S": 10, "H": 2, "R": 12, "F": 2, "D": 1}
    prefixes |= {"L": 7, "M": 5, "K": 5, "G": 3, "Q": 5}
    for prefix, count in prefixes.items():
        expected = {f"{prefix}{n:02d}" for n in range(1, count + 1)}
        assert {c for c in cat.ids if c[0] == prefix} == expected
    assert len(cat.ids) == sum(prefixes.values())


def test_milestone_zero_requires_nothing() -> None:
    assert catalogue("M0").required() == []
    assert cc.check(catalogue("M0"), []) == []


def test_required_ids_follow_enforced_milestone_and_extensions() -> None:
    assert catalogue("M1").required() == ["C01"]
    assert catalogue("M3").required() == ["C01", "S01"]
    assert catalogue("M1", ("qsy",)).required() == ["C01", "Q01"]


def test_gate_green_with_one_passing_test_per_required_id() -> None:
    assert cc.check(catalogue(), [result("t::c01", "C01")]) == []


def test_missing_test_fails() -> None:
    assert cc.check(catalogue(), []) == ["C01: required at M1 but has no test"]


@pytest.mark.parametrize("outcome", ["failed", "skipped", "not_run"])
def test_test_that_did_not_pass_fails(outcome: str) -> None:
    errors = cc.check(catalogue(), [result("t::c01", "C01", outcome=outcome)])
    assert errors == [f"C01: test t::c01 {outcome}"]


def test_unknown_id_fails() -> None:
    errors = cc.check(catalogue(), [result("t::c01", "C01"), result("t::x", "X99")])
    assert errors == ["t::x: conformance ID X99 is not in the catalogue"]


def test_id_claimed_twice_fails() -> None:
    errors = cc.check(catalogue(), [result("t::a", "C01"), result("t::b", "C01")])
    assert errors == ["C01: claimed by 2 tests, expected exactly one (t::a, t::b)"]


def test_future_milestone_test_may_exist_early() -> None:
    assert cc.check(catalogue(), [result("t::c01", "C01"), result("t::s01", "S01")]) == []


@pytest.mark.parametrize(
    "data",
    [
        {"enforced_milestone": "1", "ids": {"C01": {"milestone": "M1"}}},
        {"enforced_milestone": "M1", "ids": {}},
        {"enforced_milestone": "M1", "ids": {"c1": {"milestone": "M1"}}},
        {"enforced_milestone": "M1", "ids": {"C01": {"milestone": "M01"}}},
        {
            "enforced_milestone": "M1",
            "claimed_extensions": "qsy",
            "ids": {"C01": {"milestone": "M1"}},
        },
    ],
)
def test_malformed_catalogue_rejected(data: dict[str, object]) -> None:
    with pytest.raises(cc.CatalogueError):
        cc.load_catalogue(data)


def test_conformance_main_end_to_end(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # The real catalogue enforces M7 (decision 0144) and claims qsy (decision 0109): an
    # empty report fails, and one passing test per required ID passes.
    report = tmp_path / "r.json"
    report.write_text('{"tests": []}', encoding="utf-8")
    assert cc.main(["--catalogue", str(CATALOGUE), "--report", str(report)]) == 1
    capsys.readouterr()
    required = [f"C0{n}" for n in range(1, 10)] + [f"A0{n}" for n in range(1, 7)]
    required += ["K01", "K02", "K03", "H01", "H02"]
    required += [f"S{n:02d}" for n in range(1, 11)] + [f"L0{n}" for n in range(1, 8)]
    required += [f"R{n:02d}" for n in range(1, 13)] + ["F01", "F02", "D01", "K04", "K05"]
    required += [f"M0{n}" for n in range(1, 6)] + [f"G0{n}" for n in range(1, 4)]
    required += [f"Q0{n}" for n in range(1, 6)]
    tests = [{"nodeid": f"t::{i}", "ids": [i], "outcome": "passed"} for i in required]
    report.write_text(json.dumps({"tests": tests}), encoding="utf-8")
    assert cc.main(["--catalogue", str(CATALOGUE), "--report", str(report)]) == 0
    out = capsys.readouterr().out
    assert "enforced milestone M7, 67 required" in out
    assert "67 catalogue IDs" in out


def test_conformance_plugin_writes_report(pytester: pytest.Pytester) -> None:
    pytester.makeconftest((ROOT / "tests" / "conftest.py").read_text(encoding="utf-8"))
    pytester.makeini("[pytest]\nmarkers =\n    conformance(id): catalogue ID\n")
    pytester.makepyfile(
        """
        import pytest

        @pytest.mark.conformance("C01")
        def test_pass(): pass

        @pytest.mark.conformance("C02")
        def test_fail(): assert False

        @pytest.mark.conformance("C03")
        @pytest.mark.skip
        def test_skip(): pass

        @pytest.mark.conformance("C04")
        @pytest.mark.xfail(strict=False)
        def test_xfail(): assert False

        def test_unmarked(): pass
        """
    )
    pytester.runpytest("--conformance-report=report.json")
    report = cc.load_report(json.loads((pytester.path / "report.json").read_text(encoding="utf-8")))
    outcomes = {r.ids: r.outcome for r in report}
    assert outcomes == {
        ("C01",): "passed",
        ("C02",): "failed",
        ("C03",): "skipped",
        ("C04",): "skipped",
    }


def test_conformance_plugin_rejects_bad_marker(pytester: pytest.Pytester) -> None:
    pytester.makeconftest((ROOT / "tests" / "conftest.py").read_text(encoding="utf-8"))
    pytester.makeini("[pytest]\nmarkers =\n    conformance(id): catalogue ID\n")
    pytester.makepyfile(
        """
        import pytest

        @pytest.mark.conformance("c1")
        def test_bad(): pass
        """
    )
    res = pytester.runpytest("--conformance-report=report.json")
    assert res.ret == pytest.ExitCode.USAGE_ERROR


# --- gate 6: coverage ---------------------------------------------------------


def file_summary(stmts: int, covered: int, branches: int = 0, cov_br: int = 0) -> dict[str, object]:
    return {
        "summary": {
            "num_statements": stmts,
            "covered_lines": covered,
            "num_branches": branches,
            "covered_branches": cov_br,
        }
    }


@pytest.mark.parametrize(
    ("path", "package"),
    [
        ("src/pyrsos/codec/crc32c.py", "codec"),
        ("/abs/site-packages/pyrsos/state/session.py", "state"),
        ("src\\pyrsos\\apps\\im\\codec.py", "apps"),
        ("src/pyrsos/__init__.py", None),
        ("tools/ci/check_dco.py", None),
    ],
)
def test_package_of(path: str, package: str | None) -> None:
    assert cov.package_of(path) == package


def test_empty_packages_pass_trivially() -> None:
    lines, failures = cov.evaluate({"files": {"src/pyrsos/__init__.py": file_summary(2, 2)}})
    assert failures == []
    assert any("codec" in line and "n/a" in line for line in lines)


def test_package_below_threshold_fails() -> None:
    report = {
        "files": {
            "src/pyrsos/codec/a.py": file_summary(90, 85, 10, 9),  # 94%
            "src/pyrsos/gateway/b.py": file_summary(100, 100),
        }
    }
    _, failures = cov.evaluate(report)
    assert failures == ["coverage of codec is 94.00%, below 95%"]


def test_overall_threshold() -> None:
    report = {
        "files": {
            "src/pyrsos/transport/a.py": file_summary(10, 10),
            "src/pyrsos/gateway/b.py": file_summary(90, 60),
        }
    }
    _, failures = cov.evaluate(report)
    assert failures == ["coverage of overall is 70.00%, below 80%"]


def test_coverage_main(tmp_path: Path) -> None:
    good = tmp_path / "good.json"
    good.write_text('{"files": {}}', encoding="utf-8")
    assert cov.main([str(good)]) == 0
    bad = tmp_path / "bad.json"
    summary = {"num_statements": 10, "covered_lines": 1}
    bad.write_text(json.dumps({"files": {"src/pyrsos/state/x.py": {"summary": summary}}}))
    assert cov.main([str(bad)]) == 1


# --- gate 8: DCO --------------------------------------------------------------


@pytest.mark.parametrize(
    ("message", "ok"),
    [
        ("feat: x\n\nSigned-off-by: Αθανάσιος Παράδειγμα <ham@example.org>\n", True),
        ("feat: x\n\nSigned-off-by: A B <a@b.c>\nCo-authored-by: C <c@d.e>", True),
        ("feat: x\n", False),
        ("feat: x\n\nSigned-off-by: A B\n", False),
        ("feat: x\n\nSigned-off-by: <a@b.c>\n", False),
        ("feat: x\n\nsigned-off-by: A B <a@b.c>\n", False),
        ("feat: x\n\nSee Signed-off-by: A B <a@b.c> in text\n", False),
    ],
)
def test_has_signoff(message: str, ok: bool) -> None:
    assert dco.has_signoff(message) is ok


def test_merge_commits_skipped_and_unsigned_reported() -> None:
    raw = (
        "a" * 40
        + "\x00p1\x00feat: signed\n\nSigned-off-by: A <a@b.c>\n\x1e\n"
        + "b" * 40
        + "\x00p1 p2\x00Merge pull request #1\n\x1e\n"
        + "c" * 40
        + "\x00p1\x00fix: unsigned\n\x1e\n"
    )
    commits = dco.parse_log(raw)
    assert [c.parents for c in commits] == [1, 2, 1]
    assert dco.failures(commits) == [
        "cccccccccccc 'fix: unsigned' has no 'Signed-off-by: Name <email>' line (git commit -s)"
    ]


def git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=T Tester", "-c", "user.email=t@example.org", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


def test_dco_main_against_a_real_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Self-contained history: the outcome must not depend on how CI cloned this
    # repository (shallow checkouts of a PR merge commit have a parentless root).
    git(tmp_path, "init", "-q")
    git(tmp_path, "commit", "-q", "--allow-empty", "-s", "-m", "feat: signed")
    monkeypatch.chdir(tmp_path)
    assert dco.main(["HEAD"]) == 0
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "fix: unsigned")
    assert dco.main(["HEAD"]) == 1
    assert "'fix: unsigned' has no" in capsys.readouterr().out
    assert dco.main(["HEAD~1"]) == 0
