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
    from pyrsos.codec import DecodeContext, DiscoveryHeader, ProfileRef, Tlv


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


def _ref(pair: list[Any]) -> "ProfileRef":
    from pyrsos.codec import ProfileRef

    return ProfileRef(int(pair[0], 16), pair[1])


def _params(params: list[dict[str, Any]]) -> tuple["Tlv", ...]:
    # The only parameter in the vectors is Pyrsos-IM max_text (spec 10.1): TLV
    # 0x10 with a 2-byte big-endian value.
    from pyrsos.codec import Tlv

    out = []
    for p in params:
        assert set(p) == {"type", "max_text"}, p
        out.append(Tlv(p["type"], p["max_text"].to_bytes(2, "big")))
    return tuple(out)


def _beacon_tlv(t: dict[str, Any]) -> object:
    from pyrsos.codec import ApplicationProfiles, LinkProfiles, MaidenheadLocator

    if "locator" in t:
        return MaidenheadLocator(t["locator"])
    if "link_profiles" in t:
        return LinkProfiles(tuple(_ref(p) for p in t["link_profiles"]))
    if "app_profiles" in t:
        return ApplicationProfiles(tuple(_ref(p) for p in t["app_profiles"]))
    assert t.get("skipped") is True, t
    return ("skipped", t["type"])  # the vector names the type only; tests check the type


def discovery_expectation(vector: dict[str, Any]) -> tuple["DiscoveryHeader", object]:
    """Header and body a decoder must produce for a discovery vector, built from
    the JSON fields only (spec 14.1). Skipped TLVs appear as ("skipped", type)."""
    from pyrsos.codec import (
        Beacon,
        ChannelRequest,
        ChannelResult,
        DiscoveryHeader,
        ProfileRef,
        Resume,
        ResumeAck,
        SessionAccept,
        SessionReject,
        SessionRequest,
    )
    from pyrsos.codec.registry import Capability, FrameType, ResumeCause, ResumeStatus

    f = vector["fields"]
    ftype = FrameType[f["type"]]
    header = DiscoveryHeader(ftype, f["sequence"], vector["source"], vector["destination"])
    body: object
    if ftype is FrameType.BEACON:
        tlvs = tuple(_beacon_tlv(t) for t in f["tlvs"])
        caps = Capability(f["capabilities"])
        body = Beacon(f["status"], caps, f["presence_ttl"], f["channel_profile"], tlvs)
    elif ftype is FrameType.SESSION_REQUEST:
        assert f["tlvs"] == []
        channels = tuple(
            ChannelRequest(ProfileRef(int(c["app"], 16), c["version"]), _params(c["params"]))
            for c in f["channels"]
        )
        body = SessionRequest(
            f["request_id"],
            int(f["initiator_half"], 16),
            Capability(f["capabilities"]),
            f["max_record"],
            f["credit"],
            tuple(_ref(p) for p in f["link_offers"]),
            channels,
            (),
        )
    elif ftype is FrameType.SESSION_ACCEPT:
        assert f["tlvs"] == []
        results = tuple(ChannelResult(c["status"], _params(c["params"])) for c in f["channels"])
        body = SessionAccept(
            f["request_id"],
            int(f["session_id"], 16),
            Capability(f["capabilities"]),
            f["max_record"],
            f["credit"],
            _ref(f["link"]),
            results,
            (),
        )
    elif ftype is FrameType.SESSION_REJECT:
        body = SessionReject(f["request_id"], f["reason"], f["retry_after"])
    elif ftype is FrameType.RESUME:
        body = Resume(int(f["session_id"], 16), ResumeCause(f["cause"]), f["transition_id"])
    else:
        assert ftype is FrameType.RESUME_ACK
        body = ResumeAck(int(f["session_id"], 16), ResumeStatus(f["status"]), f["credit"])
    return header, body
