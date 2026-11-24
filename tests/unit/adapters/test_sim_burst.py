# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pyrsos-SIM burst format and parameters: spec Appendix A.1-A.3 (T2.3)."""

import tomllib
from pathlib import Path

import pytest

from pyrsos.adapters.sim import (
    BurstError,
    BurstType,
    DataBurst,
    RateBurst,
    decode_burst,
    encode_burst,
    profile,
)

ROOT = Path(__file__).resolve().parents[3]


def test_parameters_match_the_registry() -> None:
    reg = tomllib.loads((ROOT / "docs/registry/link-profiles.toml").read_text(encoding="utf-8"))
    (sim,) = [p for p in reg["profile"] if p["id"] == 0x8001]
    assert profile.PROFILE.profile_id == sim["id"] and profile.PROFILE.version == sim["version"]
    assert (sim["mtu"], sim["discovery_max"]) == (profile.MTU, profile.DISCOVERY_MAX)
    assert sim["frames_per_burst"] == [profile.FRAMES_PER_BURST_MIN, profile.FRAMES_PER_BURST_MAX]
    assert sim["max_burst_s"] * 1000 == profile.MAX_BURST_MS
    assert sim["anti_replay_window"] == profile.ANTI_REPLAY_WINDOW
    assert sim["robust_mode"] == profile.ROBUST_MODE
    assert {m["mode"]: m["rate_bps"] for m in sim["mode"]} == profile.RATE_BPS
    caps = profile.capabilities()
    assert (caps.mtu, caps.link_arq, caps.soft_combining) == (256, sim["link_arq"], False)


def test_airtime_model() -> None:
    # A.2: 0.5 s preamble + 8 x bytes / rate.
    assert profile.airtime_ms(0, 0) == 500
    assert profile.airtime_ms(300, 0) == 500 + 8000
    assert profile.airtime_ms(300, 1) == 500 + 2000
    assert profile.airtime_ms(1, 2) == 500 + 4  # rounded up from 3.33 ms


# ------------------------------------------------------------- data bursts


@pytest.mark.parametrize("mode", [0, 1, 2])
def test_data_burst_round_trip_keeps_exact_boundaries(mode: int) -> None:
    frames = (b"\x01", b"\x00\x02\x00\x02", bytes(range(100)))  # lengths that look like headers
    raw = encode_burst(DataBurst(mode, frames))
    assert raw[:3] == bytes([0, mode, 3])
    assert raw[3:5] == b"\x00\x01"
    assert decode_burst(raw) == DataBurst(mode, frames)


def test_data_burst_layout() -> None:
    assert encode_burst(DataBurst(1, (b"ab", b"c"))) == bytes.fromhex("00 01 02 0002 6162 0001 63")


def test_eight_full_frames_fit_only_in_the_faster_modes() -> None:
    eight = DataBurst(2, (bytes(256),) * 8)
    assert decode_burst(encode_burst(eight)) == eight
    # 8 x 258 + 3 bytes at 300 bit/s is about 55 s, far over the 10 s limit (A.1).
    with pytest.raises(BurstError, match="10 s"):
        encode_burst(DataBurst(0, (bytes(256),) * 8))
    # The largest robust burst is 356 bytes: 3 + (2 + 256) + (2 + 93).
    largest_robust = DataBurst(0, (bytes(256), bytes(93)))
    assert len(encode_burst(largest_robust)) == 356
    assert profile.airtime_ms(356, 0) <= profile.MAX_BURST_MS < profile.airtime_ms(357, 0)
    with pytest.raises(BurstError, match="10 s"):
        encode_burst(DataBurst(0, (bytes(256), bytes(94))))


@pytest.mark.parametrize(
    "burst",
    [
        DataBurst(0, ()),
        DataBurst(2, (b"x",) * 9),
        DataBurst(0, (b"",)),
        DataBurst(2, (bytes(257),)),
        DataBurst(3, (b"x",)),
    ],
)
def test_data_burst_encoder_refuses(burst: DataBurst) -> None:
    with pytest.raises(BurstError):
        encode_burst(burst)


# ------------------------------------------------------------- rate bursts


@pytest.mark.parametrize(
    "btype", [BurstType.RATE_REQUEST, BurstType.RATE_ACCEPT, BurstType.RATE_CONFIRM]
)
def test_rate_bursts_round_trip_in_mode_0(btype: BurstType) -> None:
    raw = encode_burst(RateBurst(btype, 0xFF, 2))
    assert raw == bytes([btype, 0, 0xFF, 2])
    assert decode_burst(raw) == RateBurst(btype, 0xFF, 2)


def test_rate_burst_encoder_refuses() -> None:
    for bad in (
        RateBurst(BurstType.DATA, 1, 1),
        RateBurst(BurstType.RATE_REQUEST, 256, 1),
        RateBurst(BurstType.RATE_REQUEST, -1, 1),
        RateBurst(BurstType.RATE_ACCEPT, 1, 3),
    ):
        with pytest.raises(BurstError):
            encode_burst(bad)


# ----------------------------------------------------------------- decoder


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"\x00",
        b"\x04\x00\x01\x01",  # unknown burst type
        b"\x01\x01\x01\x01",  # rate burst outside mode 0
        b"\x01\x00\x01",  # rate burst too short
        b"\x01\x00\x01\x01\x00",  # rate burst too long
        b"\x02\x00\x01\x03",  # unknown requested mode
        b"\x00\x03\x01\x00\x01x",  # unknown data mode
        b"\x00\x00",  # no frame count
        b"\x00\x00\x00",  # zero frames
        b"\x00\x00\x09" + b"\x00\x01x" * 9,  # nine frames
        b"\x00\x00\x01\x00",  # truncated length
        b"\x00\x00\x01\x00\x00",  # empty frame
        b"\x00\x00\x01\x01\x01" + bytes(257),  # frame above the MTU
        b"\x00\x00\x01\x00\x05abcd",  # frame past the end
        b"\x00\x00\x02\x00\x01a",  # second frame missing
        b"\x00\x00\x01\x00\x01ab",  # trailing byte
    ],
)
def test_decoder_rejects(raw: bytes) -> None:
    with pytest.raises(BurstError):
        decode_burst(raw)
