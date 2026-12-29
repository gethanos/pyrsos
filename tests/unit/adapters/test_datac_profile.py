# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Pyrsos-DATAC link profile: parameters and blocks (T7.3, spec 11.8)."""

import json
import re
import tomllib
from array import array
from collections.abc import Sequence
from typing import Any

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from pyrsos.adapters.datac import profile
from pyrsos.adapters.datac.block import (
    FORMAT,
    BlockError,
    Item,
    Joiner,
    Part,
    PartCode,
    RateCode,
    RateItem,
    decode_block,
    encode_block,
    item_size,
    parts_of,
    room,
)
from pyrsos.adapters.datac.codec2 import SAMPLE_RATE, Codec2
from pyrsos.codec.constants import MTU_MIN
from tests.codec2 import needs_codec2
from tests.golden import LINK_PROFILES
from tests.spec_text import ROOT, table

DOCUMENT = (ROOT / "docs/profiles/pyrsos-datac.md").read_text(encoding="utf-8")
VECTORS: dict[str, Any] = json.loads(
    (ROOT / "vectors/pyrsos-datac-vectors.json").read_text(encoding="utf-8")
)
RATE = RateItem(RateCode.REQUEST, 0x3A7C51E2, 1, 0, 1)


def registered() -> dict[str, Any]:
    data = tomllib.loads(LINK_PROFILES.read_text(encoding="utf-8"))
    (entry,) = [p for p in data["profile"] if p["id"] == profile.PROFILE.profile_id]
    return entry


# ------------------------------------------------------------- parameters


def test_the_registry_the_code_and_the_document_agree() -> None:
    entry = registered()
    assert (entry["version"], entry["mtu"], entry["discovery_max"]) == (
        profile.PROFILE.version,
        profile.MTU,
        profile.DISCOVERY_MAX,
    )
    assert entry["blocks_per_burst"] == profile.BLOCKS_PER_BURST
    assert entry["anti_replay_window"] == profile.ANTI_REPLAY_WINDOW
    assert entry["robust_mode"] == profile.ROBUST_MODE
    assert entry["rf"] is False and "its field tests are\nunder way" in DOCUMENT
    assert entry["max_burst_s"] * 1000 == max(m.burst_ms for m in profile.MODES.values())
    assert [
        (m["mode"], m["name"], m["payload_bytes"], m["burst_ms"], tuple(m["audio_hz"]))
        for m in entry["mode"]
    ] == [
        (n, m.waveform.name, m.waveform.payload_bytes, m.burst_ms, m.audio_hz)
        for n, m in profile.MODES.items()
    ]

    stated = {r["Parameter"]: r["Value"] for r in table(DOCUMENT, "1. Parameters")}
    assert stated["Profile ID, version"] == "`0x0001`, 1 (interoperable range)"
    assert stated["MTU"] == f"{entry['mtu']} bytes"
    assert stated["Maximum discovery frame"] == f"{entry['discovery_max']} bytes"
    assert stated["Blocks per burst"] == str(entry["blocks_per_burst"])
    assert stated["Maximum burst duration"] == f"{entry['max_burst_s']} s"
    assert stated["Anti-replay window"] == str(entry["anti_replay_window"])
    assert stated["Link ARQ"].lower().startswith(entry["link_arq"])
    assert stated["Soft combining"] == "Not supported" and entry["soft_combining"] is False
    rows = table(DOCUMENT, "2. Modes")
    assert [
        (r["Mode"], r["Name"], r["Payload"], r["Burst"], r["Occupied audio"]) for r in rows
    ] == [
        (
            str(m["mode"]),
            m["name"],
            f"{m['payload_bytes']} bytes",
            f"{m['burst_ms'] / 1000:.2f} s",
            f"{m['audio_hz'][0]} to {m['audio_hz'][1]} Hz",
        )
        for m in entry["mode"]
    ]
    assert [r["Net rate"] for r in rows] == [
        f"{m['payload_bytes'] * 8000 / m['burst_ms']:.0f} bit/s" for m in entry["mode"]
    ]


def test_every_mode_carries_a_frame_of_the_mtu() -> None:
    assert MTU_MIN <= profile.MTU
    assert room(0) // (1 + profile.MTU) == 1 and room(1) // (1 + profile.MTU) == 4
    assert max(profile.MTU, profile.DISCOVERY_MAX) + 1 == room(profile.ROBUST_MODE)


@needs_codec2
@pytest.mark.parametrize("mode", profile.MODES)
def test_the_waveform_keeps_the_stated_length_and_bandwidth(mode: int) -> None:
    np = pytest.importorskip("numpy")
    stated = profile.MODES[mode]
    modem = Codec2().modem(stated.waveform)
    assert abs(modem.burst_samples * 1000 / SAMPLE_RATE - stated.burst_ms) <= 10

    window, power = 2_000, 0.0
    for first in range(8):
        payload = bytes(
            (first * 31 + i * i * 7) % 256 for i in range(stated.waveform.payload_bytes)
        )
        audio = np.array(array("h", modem.modulate(payload)), dtype=float)
        for at in range(0, len(audio) - window, window // 2):
            piece = audio[at : at + window] * np.hanning(window)
            power = power + np.abs(np.fft.rfft(piece)) ** 2
    hz = np.arange(window // 2 + 1) * SAMPLE_RATE / window
    low, high = stated.audio_hz
    inside = power[(hz >= low) & (hz <= high)].sum() / power.sum()
    assert inside >= 0.99
    # and it is not stated wider than it is: 100 Hz less on each side is too little
    narrower = power[(hz >= low + 100) & (hz <= high - 100)].sum() / power.sum()
    assert narrower < 0.99


# ----------------------------------------------------------------- blocks


def expected(items: Sequence[dict[str, Any]]) -> tuple[Item, ...]:
    return tuple(
        bytes.fromhex(i["frame_hex"])
        if "frame_hex" in i
        else Part(PartCode[i["part"]], bytes.fromhex(i["data_hex"]))
        if "part" in i
        else RateItem(
            RateCode[i["rate"]],
            int(i["session_id"], 16),
            i["transaction"],
            i["current_mode"],
            i["requested_mode"],
        )
        for i in items
    )


@pytest.mark.parametrize("vector", VECTORS["blocks_valid"], ids=lambda v: v["id"])
def test_valid_vectors(vector: dict[str, Any]) -> None:
    block, items = bytes.fromhex(vector["block_hex"]), expected(vector["items"])
    assert decode_block(vector["mode"], block) == items
    if items and vector["id"] != "D-UNKNOWN-CONTROL":  # which no sender of version 1 makes
        assert encode_block(vector["mode"], items) == block
        assert sum(map(item_size, items)) <= room(vector["mode"])


@pytest.mark.parametrize("vector", VECTORS["blocks_invalid"], ids=lambda v: v["id"])
def test_invalid_vectors(vector: dict[str, Any]) -> None:
    with pytest.raises(BlockError):
        decode_block(vector["mode"], bytes.fromhex(vector["block_hex"]))


@pytest.mark.parametrize(
    ("mode", "items"),
    [
        (6, (b"a",)),
        (0, (Part(PartCode.FIRST, bytes(52)),)),
        (2, (Part(PartCode.FIRST, bytes(51)),)),
        (2, (Part(PartCode.LAST, bytes(52)),)),
        (2, (Part(PartCode.LAST, b"a"), b"a")),
        (0, ()),
        (0, (b"",)),
        (1, (bytes(125),)),
        (0, (bytes(124), b"a")),
        (1, (bytes(124),) * 4 + (RATE, b"a")),
        (0, (RateItem(RateCode.CONFIRM, 1 << 32, 1, 0, 1),)),
        (0, (RateItem(RateCode.CONFIRM, 1, 256, 0, 1),)),
        (0, (RateItem(RateCode.CONFIRM, 1, 1, 2, 1),)),
        (0, (RateItem(RateCode.CONFIRM, 1, 1, 0, 2),)),
    ],
)
def test_the_encoder_refuses_what_the_profile_cannot_carry(
    mode: int, items: tuple[Item, ...]
) -> None:
    with pytest.raises(BlockError):
        encode_block(mode, items)


def test_an_unknown_mode_is_not_decoded() -> None:
    with pytest.raises(BlockError):
        decode_block(6, bytes(126))


@given(st.integers(room(2), profile.MTU))
@example(103)
@example(104)
def test_a_longer_frame_comes_back_from_its_parts(size: int) -> None:
    # Decision 0137: in the fewest blocks, each of which keeps to the profile.
    frame = bytes((7 * i + size) % 256 for i in range(size))
    parts, joiner, burst_ms = parts_of(frame), Joiner(), profile.MODES[2].burst_ms
    assert len(parts) == (2 if size <= profile.NARROW_FRAGMENT else 3) <= profile.MAX_PARTS
    joined = []
    for n, part in enumerate(parts):
        assert decode_block(2, encode_block(2, (part,))) == (part,)
        joined.append(joiner.take(part, 1_000 + n * burst_ms))
    assert joined == [None] * (len(parts) - 1) + [frame]


@pytest.mark.parametrize("size", [1, 52, 125])
def test_what_fits_a_block_or_no_frame_goes_in_no_parts(size: int) -> None:
    with pytest.raises(BlockError):
        parts_of(bytes(size))


def test_parts_that_do_not_belong_together_make_no_frame() -> None:
    first, middle, last = parts_of(bytes(range(124)))
    ms = profile.MODES[2].burst_ms
    for came in (
        [(last, 0)],
        [(middle, 0), (last, ms)],
        [(first, 0), (last, 2 * ms)],  # the middle one was lost
        [(first, 0), (middle, ms + 1_000), (last, 2 * ms + 1_000)],  # a pause between them
        [(first, 0), (middle, ms), (middle, 2 * ms), (last, 3 * ms)],  # too many
    ):
        joiner = Joiner()
        assert [joiner.take(part, at) for part, at in came] == [None] * len(came)
    joiner = Joiner()  # and a new first part starts afresh
    joiner.take(first, 0)
    came = [joiner.take(part, 300 + n * ms) for n, part in enumerate((first, middle, last))]
    assert came == [None, None, bytes(range(124))]


@pytest.mark.parametrize("vector", VECTORS["parts"], ids=lambda v: v["id"])
def test_part_vectors(vector: dict[str, Any]) -> None:
    joiner, frames = Joiner(), []
    for burst in vector["bursts"]:
        (part,) = decode_block(2, bytes.fromhex(burst["block_hex"]))
        assert isinstance(part, Part)
        frames.append(joiner.take(part, burst["end_ms"]))
    given = [bytes.fromhex(f) for f in vector["frames_hex"]]
    assert [f for f in frames if f is not None] == given


def test_the_registration_names_what_is_there() -> None:
    # Spec 11.8: every item is defined in a section of the document, and has its tests.
    sections = set(re.findall(r"^## (\d+)\.", DOCUMENT, re.M))
    for row in table(DOCUMENT, "9. Registration"):
        assert set(re.findall(r"\d+", row["Where"])) <= sections, row
    for path in re.findall(r"`((?:tests|vectors|native)/[^`]*)`", DOCUMENT):
        assert (ROOT / path).exists(), path
    assert registered()["range"] == "interoperable" and "Status: registered" in DOCUMENT


rates = st.builds(
    RateItem,
    st.sampled_from(RateCode),
    st.integers(0, 0xFFFFFFFF),
    st.integers(0, 255),
    st.sampled_from([0, 1]),
    st.sampled_from([0, 1]),
)


@given(st.sampled_from([0, 1]), st.lists(st.binary(min_size=1, max_size=124) | rates, min_size=1))
def test_what_fits_comes_back(mode: int, items: list[Item]) -> None:
    while sum(map(item_size, items)) > room(mode):
        items.pop()
    if items:
        block = encode_block(mode, tuple(items))
        assert len(block) == profile.MODES[mode].waveform.payload_bytes
        assert decode_block(mode, block) == tuple(items)


@given(st.binary(max_size=125))
@example(b"\x00")
def test_any_bytes_are_items_or_a_block_error(data: bytes) -> None:
    block = (bytes([FORMAT]) + data).ljust(126, b"\0")
    try:
        items = decode_block(0, block)
    except BlockError:
        return
    if items:  # unknown items are not kept, so only the known ones are compared
        assert decode_block(0, encode_block(0, items)) == items
