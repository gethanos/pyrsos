# SPDX-License-Identifier: AGPL-3.0-or-later
"""Callsign representation and ordering (spec 4.1, T1.2)."""

import pytest

from pyrsos.codec import (
    DecodeAction,
    DecodeError,
    compare_callsigns,
    decode_callsign,
    encode_callsign,
    is_canonical,
    lower_callsign,
    valid_callsign_length,
)
from pyrsos.codec.callsign import callsign_key
from tests.golden import by_id, discovery_callsign_bytes, frame, vectors

VALID = ["A", "SV1TEU", "SV1TEU/P", "DL/SV1TEU", "9A1A", "Q1A", "SV1TEU/QRP/M", "X" * 12, "1"]

INVALID = {
    "empty": "",
    "13 characters": "SV1TEUABCDEFG",
    "leading slash": "/SV1TEU",
    "trailing slash": "SV1TEU/",
    "double slash": "SV1TEU//P",
    "slash only": "/",
    "lowercase": "sv1teu",
    "mixed case": "Sv1TEU",
    "space": "SV1 TEU",
    "hyphen": "SV1-TEU",
    "Greek capital": "ΣV1TEU",  # looks like Latin, is not ASCII
    "fullwidth digit": "SV１TEU",
    "newline": "SV1TEU\n",
    "NUL": "SV1TEU\x00",
}


@pytest.mark.parametrize("cs", VALID)
def test_valid_callsigns(cs: str) -> None:
    assert is_canonical(cs)
    assert encode_callsign(cs) == cs.encode("ascii")
    assert decode_callsign(cs.encode("ascii")) == cs


@pytest.mark.parametrize("cs", INVALID.values(), ids=INVALID.keys())
def test_invalid_callsigns_are_not_canonical(cs: str) -> None:
    assert not is_canonical(cs)
    with pytest.raises(ValueError, match="spec 4.1"):
        encode_callsign(cs)


@pytest.mark.parametrize("cs", INVALID.values(), ids=INVALID.keys())
def test_invalid_callsigns_are_discarded_on_decode(cs: str) -> None:
    with pytest.raises(DecodeError) as exc:
        decode_callsign(cs.encode("utf-8"))
    assert exc.value.rule == "4.1"
    assert exc.value.action is DecodeAction.DISCARD
    assert exc.value.error_code is None


@pytest.mark.parametrize("raw", [b"\x80", b"SV1\xceTEU", b"\xff" * 6])
def test_non_ascii_bytes_are_discarded(raw: bytes) -> None:
    with pytest.raises(DecodeError):
        decode_callsign(raw)


@pytest.mark.parametrize("wrap", [bytes, bytearray, memoryview])
def test_decode_accepts_buffer_types(wrap: type) -> None:
    assert decode_callsign(wrap(b"SV1TEU")) == "SV1TEU"


@pytest.mark.parametrize(
    ("n", "ok"), [(0, False), (1, True), (12, True), (13, False), (255, False)]
)
def test_valid_callsign_length(n: int, ok: bool) -> None:
    assert valid_callsign_length(n) is ok


def test_encoder_never_repairs_its_input() -> None:
    with pytest.raises(ValueError):
        encode_callsign("sv1teu")  # no silent uppercasing


def test_callsigns_of_valid_discovery_vectors_decode() -> None:
    seen = 0
    for v in vectors()["frames_valid"]:
        if v["envelope"] != "discovery":
            continue
        src, dst = discovery_callsign_bytes(frame(v))
        assert decode_callsign(src) == v["source"], v["id"]
        if v["destination"] is None:
            assert dst == b"", v["id"]
        else:
            assert decode_callsign(dst) == v["destination"], v["id"]
        seen += 1
    assert seen > 0


def test_callsign_id_vector_carries_a_suffixed_callsign() -> None:
    v = by_id("V-CALLSIGN-ID-001")
    payload = bytes.fromhex(v["payload_hex"])
    assert decode_callsign(payload[1 : 1 + payload[0]]) == v["fields"]["callsign"]


# Ordering (spec 4.1): canonical ASCII bytes left to right, shorter prefix lower.


@pytest.mark.parametrize("case", vectors()["callsign_order"], ids=lambda c: f"{c['a']}-vs-{c['b']}")
def test_callsign_order_vectors(case: dict[str, str]) -> None:
    a, b, lower = case["a"], case["b"], case["lower"]
    higher = b if lower == a else a
    assert lower_callsign(a, b) == lower_callsign(b, a) == lower
    assert compare_callsigns(lower, higher) == -1
    assert compare_callsigns(higher, lower) == 1
    assert sorted([higher, lower], key=callsign_key) == [lower, higher]


def test_spec_examples_and_ascii_order() -> None:
    assert compare_callsigns("QD1ABC", "SV1TEU") == -1
    assert compare_callsigns("QS1", "QS1A") == -1  # a prefix is lower (spec 4.1)
    # '/' (0x2F) < '0'-'9' (0x30-0x39) < 'A'-'Z' (0x41-0x5A)
    assert compare_callsigns("QS1/P", "QS10") == -1
    assert compare_callsigns("QS10", "QS1A") == -1


def test_equal_callsigns_compare_equal() -> None:
    assert compare_callsigns("SV1TEU", "SV1TEU") == 0
    assert lower_callsign("SV1TEU", "SV1TEU") == "SV1TEU"


def test_ordering_rejects_non_canonical_input() -> None:
    # Comparing a non-canonical string would hide a bug: glare needs canonical identities.
    with pytest.raises(ValueError):
        compare_callsigns("sv1teu", "SV1TEU")
    with pytest.raises(ValueError):
        lower_callsign("SV1TEU", "")
