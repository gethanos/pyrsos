# SPDX-License-Identifier: AGPL-3.0-or-later
"""Properties of CRC-32C and callsigns (Guide 7.1); decoder fuzzing follows in T1.8."""

from hypothesis import given
from hypothesis import strategies as st

import pyrsos.codec.crc32c as crcmod
from pyrsos.codec import (
    DecodeError,
    append_crc,
    compare_callsigns,
    crc_ok,
    decode_callsign,
    encode_callsign,
    is_canonical,
)
from pyrsos.codec.constants import CALLSIGN_MAX_LEN

ACCEL = crcmod.load_accelerator()

part = st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", min_size=1, max_size=12)
canonical = (
    st.lists(part, min_size=1, max_size=4)
    .map("/".join)
    .filter(lambda s: len(s) <= CALLSIGN_MAX_LEN)
)


@given(st.binary(max_size=600), st.integers(0, 600))
def test_split_computation_equals_one_shot(data: bytes, cut: int) -> None:
    whole = crcmod.crc32c_python(data)
    assert crcmod.crc32c_python(data[cut:], crcmod.crc32c_python(data[:cut])) == whole


@given(st.binary(max_size=600))
def test_accelerator_agrees_with_reference(data: bytes) -> None:
    if ACCEL is not None:
        assert ACCEL(data, 0) == crcmod.crc32c_python(data)


@given(st.binary(max_size=600))
def test_append_then_check(data: bytes) -> None:
    assert crc_ok(append_crc(data))


@given(st.binary(min_size=1, max_size=600), st.data())
def test_single_bit_error_detected(data: bytes, draw: st.DataObject) -> None:
    sealed = bytearray(append_crc(data))
    bit = draw.draw(st.integers(0, len(sealed) * 8 - 1))
    sealed[bit // 8] ^= 1 << (bit % 8)
    assert not crc_ok(sealed)


@given(canonical)
def test_canonical_round_trip(cs: str) -> None:
    assert is_canonical(cs)
    assert decode_callsign(encode_callsign(cs)) == cs


@given(st.binary(max_size=16))
def test_decode_accepts_exactly_the_canonical_strings(raw: bytes) -> None:
    try:
        cs = decode_callsign(raw)
    except DecodeError:
        try:
            text = raw.decode("ascii")
        except UnicodeDecodeError:
            return
        assert not is_canonical(text)
    else:
        assert is_canonical(cs) and cs.encode("ascii") == raw


@given(canonical, canonical, canonical)
def test_order_is_a_total_order(a: str, b: str, c: str) -> None:
    assert compare_callsigns(a, b) == -compare_callsigns(b, a)
    assert (compare_callsigns(a, b) == 0) == (a == b)
    if compare_callsigns(a, b) <= 0 and compare_callsigns(b, c) <= 0:
        assert compare_callsigns(a, c) <= 0
