# SPDX-License-Identifier: AGPL-3.0-or-later
"""The repository's machine-readable copies agree with the specification text.

docs/spec/hfnet-spec-v1.0.md is authoritative (decision 0002). Registry files
and the conformance catalogue repeat some of its values for code and CI; these
tests fail as soon as either side changes without the other.
"""

import re
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "docs" / "spec" / "hfnet-spec-v1.0.md"
GUIDE = ROOT / "docs" / "guide" / "hfnet-guide-v1.0.md"
REGISTRY = ROOT / "docs" / "registry"
CATALOGUE = ROOT / "tests" / "conformance" / "catalogue.toml"


def section(text: str, heading: str) -> str:
    """Body of the Markdown section whose heading starts with ``heading``."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(#+) (.*)$", line)
        if m and m.group(2).startswith(heading):
            level = len(m.group(1))
            body = []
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


@pytest.fixture(scope="module")
def spec() -> str:
    return SPEC.read_text(encoding="utf-8")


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
    assert rows[0]["Revision"] == "1.0 rev 3"
    assert "1.0 rev 3" in spec.splitlines()[3]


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
    assert "Gate: S, H, L tests and A05" in gates
    assert {ids[f"A0{n}"]["milestone"] for n in range(1, 5)} == {"M1"}
    assert ids["A05"]["milestone"] == "M3"


# --- application profile registry (spec 5.8, 10) ------------------------------


def test_app_profiles_unique_and_in_spec_ranges(spec: str) -> None:
    profiles = load("app-profiles.toml")
    keys = [(p["id"], p["version"]) for p in profiles]
    assert len(keys) == len(set(keys))
    for p in profiles:
        assert p["range"] == range_class(spec, p["id"], "Application profiles")


def test_hfnet_im_entry_matches_section_10(spec: str) -> None:
    (im,) = [p for p in load("app-profiles.toml") if p["id"] == 0x0001]
    assert im["name"] == "HFNET-IM"
    assert im["version"] == 1
    section(spec, "10. HFNET-IM application profile (ID 0x0001, version 1)")


# --- link profile registry (spec 5.8, Appendix A) -----------------------------


def test_link_profiles_unique_and_in_spec_ranges(spec: str) -> None:
    profiles = load("link-profiles.toml")
    keys = [(p["id"], p["version"]) for p in profiles]
    assert len(keys) == len(set(keys))
    for p in profiles:
        assert p["range"] == range_class(spec, p["id"], "Link profiles")


def test_hfnet_sim_entry_matches_appendix_a(spec: str) -> None:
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
    assert "MUST NOT be used on RF" in section(spec, "Appendix A. Link profile 0x8001 v1")

    modes = table(spec, "A.2 Modes and airtime")
    assert [(m["mode"], m["name"], f"{m['rate_bps']} bit/s") for m in sim["mode"]] == [
        (int(r["Mode"]), r["Name"], r["Net rate"]) for r in modes
    ]
    robust = [int(r["Mode"]) for r in modes if r["Use"].startswith("Robust mode")]
    assert robust == [sim["robust_mode"]]
