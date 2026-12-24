# SPDX-License-Identifier: AGPL-3.0-or-later
"""The repository's machine-readable copies agree with the specification text.

docs/spec/pyrsos-spec-v1.0.md is authoritative (decision 0002). Registry files
and the conformance catalogue repeat some of its values for code and CI; these
tests fail as soon as either side changes without the other.
"""

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest

from tests.spec_text import section, table

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "docs" / "spec" / "pyrsos-spec-v1.0.md"
GUIDE = ROOT / "docs" / "guide" / "pyrsos-guide-v1.0.md"
REGISTRY = ROOT / "docs" / "registry"
CATALOGUE = ROOT / "tests" / "conformance" / "catalogue.toml"


def load(name: str) -> list[dict[str, Any]]:
    data = tomllib.loads((REGISTRY / name).read_text(encoding="utf-8"))
    profiles: list[dict[str, Any]] = data["profile"]
    return profiles


def range_class(spec: str, profile_id: int, column: str) -> str:
    """Registry class of an ID according to the spec 5.8 table."""
    for row in table(spec, "5.8 Profile registries"):
        bounds = [int(x, 16) for x in re.findall(r"`(0x[0-9A-F]{4})`", row["ID range"])]
        lo, hi = bounds[0], bounds[-1]
        if lo <= profile_id <= hi:
            cell = row[column].lower()
            for cls in ("invalid", "interoperable", "registered", "experimental"):
                if cls in cell:
                    return cls
    raise AssertionError(f"0x{profile_id:04X} not covered by spec 5.8")


# --- documents ---------------------------------------------------------------


@pytest.mark.parametrize("path", [SPEC, GUIDE])
def test_documents_carry_spdx_header(path: Path) -> None:
    first = path.read_text(encoding="utf-8").splitlines()[0]
    assert first == "<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->"


def test_spec_revision_history_lists_current_revision(spec: str) -> None:
    rows = table(spec, "16.4 Revision history")
    assert rows[0]["Revision"] == "1.0 rev 13"
    assert spec.splitlines()[3].startswith("1.0 rev 13 ")


def test_an_unreleased_revision_says_so(spec: str) -> None:
    # Decision 0078: a revision is cut only at a release. Until then main carries
    # one working revision, marked draft in the header and in its history row,
    # and dated only when released; every revision below it carries a date.
    header, rows = spec.splitlines()[3], table(spec, "16.4 Revision history")
    draft = "(draft, unreleased)" in header
    assert draft == (rows[0]["Date"] == "draft")
    assert all(r["Date"] != "draft" for r in rows[1:])


def test_frame_type_table_points_at_the_defining_sections(spec: str) -> None:
    for row in table(spec, "5.5 Frame types"):
        ref = row["Section"]
        if not re.fullmatch(r"\d+(\.\d+)?", ref):
            continue
        prefix = f"{ref} " if "." in ref else f"{ref}. "
        body = section(spec, prefix, with_heading=True).replace("\\_", "_")
        for name in row["Type"].replace("\\_", "_").split(","):
            assert name.strip() in body, (row["Value"], name, ref)


def test_spec_uses_wire_version_of_the_vectors(spec: str) -> None:
    assert "the wire version restarts at `0x01`" in spec


# --- conformance catalogue (spec 14.4, 15.2) ---------------------------------


def test_catalogue_lists_exactly_the_spec_14_4_ids(spec: str) -> None:
    spec_ids = [row["ID"] for row in table(spec, "14.4 Test catalogue")]
    catalogue = tomllib.loads(CATALOGUE.read_text(encoding="utf-8"))
    assert len(spec_ids) == len(set(spec_ids))
    assert set(catalogue["ids"]) == set(spec_ids)


def test_catalogue_milestones_follow_spec_15_2_gates(spec: str) -> None:
    ids = tomllib.loads(CATALOGUE.read_text(encoding="utf-8"))["ids"]
    gates = section(spec, "15.2 Milestones and gates")
    assert "M1 Codecs.** Gate: tests C01 to C09 and A01 to A04 pass" in gates
    assert "Gate: S, H, L tests, A05 and A06" in gates
    assert {ids[f"A0{n}"]["milestone"] for n in range(1, 5)} == {"M1"}
    assert ids["A05"]["milestone"] == ids["A06"]["milestone"] == "M3"
    # rev 8: QSY is built and tested in simulation at M6 (decision 0011).
    assert "M6 Multi-station simulation and QSY.**" in gates
    assert "Q01 to Q05 pass" in gates
    qsy = {k: v for k, v in ids.items() if k.startswith("Q")}
    assert set(qsy) == {f"Q0{n}" for n in range(1, 6)}
    assert {(v["milestone"], v["extension"]) for v in qsy.values()} == {("M6", "qsy")}


# --- application profile registry (spec 5.8, 10) ------------------------------


def test_app_profiles_unique_and_in_spec_ranges(spec: str) -> None:
    profiles = load("app-profiles.toml")
    keys = [(p["id"], p["version"]) for p in profiles]
    assert len(keys) == len(set(keys))
    for p in profiles:
        assert p["range"] == range_class(spec, p["id"], "Application profiles")


def test_pyrsos_im_entry_matches_section_10(spec: str) -> None:
    (im,) = [p for p in load("app-profiles.toml") if p["id"] == 0x0001]
    assert im["name"] == "Pyrsos-IM"
    assert im["version"] == 1
    section(spec, "10. Pyrsos-IM application profile (ID 0x0001, version 1)")


# --- link profile registry (spec 5.8, Appendix A) -----------------------------


def test_link_profiles_unique_and_in_spec_ranges(spec: str) -> None:
    profiles = load("link-profiles.toml")
    keys = [(p["id"], p["version"]) for p in profiles]
    assert len(keys) == len(set(keys))
    for p in profiles:
        assert p["range"] == range_class(spec, p["id"], "Link profiles")


def test_pyrsos_sim_entry_matches_appendix_a(spec: str) -> None:
    (sim,) = [p for p in load("link-profiles.toml") if p["id"] == 0x8001]
    params = {r["Parameter"]: r["Value"] for r in table(spec, "A.1 Parameters")}
    assert (
        params["Profile ID, version"]
        == f"`0x{sim['id']:04X}`, {sim['version']} (experimental range)"
    )
    assert params["MTU"] == f"{sim['mtu']} bytes"
    assert params["Maximum discovery frame"] == f"{sim['discovery_max']} bytes"
    lo, hi = sim["frames_per_burst"]
    assert params["Frames per burst"] == f"{lo} to {hi}"
    assert params["Maximum burst duration"] == f"{sim['max_burst_s']} s"
    assert params["Anti-replay window"] == str(sim["anti_replay_window"])
    assert params["Link ARQ"].lower().startswith(sim["link_arq"])
    assert params["Soft combining"] == ("Supported" if sim["soft_combining"] else "Not supported")
    assert sim["rf"] is False
    assert "exists only in simulation" in section(spec, "Appendix A. Link profile 0x8001 v1")

    modes = table(spec, "A.2 Modes and airtime")
    assert [(m["mode"], m["name"], f"{m['rate_bps']} bit/s") for m in sim["mode"]] == [
        (int(r["Mode"]), r["Name"], r["Net rate"]) for r in modes
    ]
    robust = [int(r["Mode"]) for r in modes if r["Use"].startswith("Robust mode")]
    assert robust == [sim["robust_mode"]]
