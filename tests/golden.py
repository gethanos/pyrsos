# SPDX-License-Identifier: AGPL-3.0-or-later
"""Golden vectors of vectors/pyrsos-v1-vectors.json, for tests (spec 14.1).

Only reads the file; helpers that pick bytes out of a frame do so by the spec
5.1 offsets, never through the codec under test.
"""

import json
import tomllib
from functools import cache
from typing import TYPE_CHECKING, Any

from tests.spec_text import ROOT

VECTORS = ROOT / "vectors" / "pyrsos-v1-vectors.json"
LINK_PROFILES = ROOT / "docs" / "registry" / "link-profiles.toml"

if TYPE_CHECKING:
    from pyrsos.codec import DecodeContext


@cache
def vectors() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(VECTORS.read_text(encoding="utf-8"))
    return data


def frame(vector: dict[str, Any]) -> bytes:
    return bytes.fromhex(vector["frame_hex"])


def by_id(vector_id: str) -> dict[str, Any]:
    for key in ("frames_valid", "frames_invalid"):
        for v in vectors()[key]:
            if v["id"] == vector_id:
                return dict(v)
    raise KeyError(vector_id)


def discovery_callsign_bytes(data: bytes) -> tuple[bytes, bytes]:
    """Source and destination callsign bytes of a discovery frame (spec 5.1 offsets)."""
    src_len, dst_len = data[5], data[6]
    src = data[7 : 7 + src_len]
    dst = data[7 + src_len : 7 + src_len + dst_len]
    return src, dst


def ctx_sim() -> "DecodeContext":
    """Decode context of the Pyrsos-SIM profile (spec Appendix A.1): MTU 256, discovery 128."""
    from pyrsos.codec import DecodeContext

    profile = tomllib.loads(LINK_PROFILES.read_text(encoding="utf-8"))["profile"]
    sim = next(p for p in profile if p["name"] == "Pyrsos-SIM")
    return DecodeContext(mtu=sim["mtu"], discovery_max=sim["discovery_max"])
