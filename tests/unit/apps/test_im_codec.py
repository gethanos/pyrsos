# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pyrsos-IM codec: spec 10.1 to 10.3 step 1 (T5.1)."""

import random

import pytest

from pyrsos.apps.im import (
    MAX_TEXT_DEFAULT,
    ImRecordError,
    ImReject,
    Message,
    decode_record,
    encode_message,
    max_text_param,
    new_uid,
    peer_max_text,
)


def reject(record: bytes, max_text: int = MAX_TEXT_DEFAULT) -> ImReject:
    with pytest.raises(ImRecordError) as caught:
        decode_record(record, max_text)
    return caught.value.reason


def test_text_is_kept_exactly_as_sent() -> None:
    # Spec 10.3: no normalization. A decomposed é stays two code points; NUL and
    # leading or trailing spaces stay too.
    for text in ("e\u0301", " 73 ", "a\x00b", "ΓΕΙΑ ΣΟΥ ΚΟΣΜΕ", "\U0001f4fb"):
        m = Message(1, 0, text)
        assert decode_record(encode_message(m)) == m


def test_length_counts_bytes_and_the_maximum_is_the_receivers() -> None:
    four_k = Message(2, 3, "x" * 4096)
    assert decode_record(encode_message(four_k)) == four_k
    greek = Message(2, 3, "Ω" * 100)  # 200 bytes
    record = encode_message(greek)
    assert reject(record, max_text=199) is ImReject.TEXT_TOO_LONG
    assert decode_record(record, max_text=200) == greek
    with pytest.raises(ValueError, match="exceeds the peer"):
        encode_message(greek, max_text=199)


def test_records_that_are_rejected() -> None:
    assert reject(b"") is ImReject.UNKNOWN_TYPE
    assert reject(b"\x02" + bytes(20)) is ImReject.UNKNOWN_TYPE  # read receipt: reserved
    assert reject(b"\x01" + bytes(11)) is ImReject.UNKNOWN_TYPE  # one byte short
    assert reject(b"\x01" + bytes(12)) is ImReject.EMPTY_TEXT
    assert reject(b"\x01" + bytes(12) + b"\xff") is ImReject.INVALID_UTF8
    assert reject(b"\x01" + bytes(12) + b"\xe2\x82") is ImReject.INVALID_UTF8  # cut short
    assert ImReject.STORAGE_FAILURE & 0x80  # retryable (spec 7.4 bit 7)


def test_messages_that_cannot_be_built_or_sent() -> None:
    for bad in (
        dict(uid=-1, created=0),
        dict(uid=1 << 64, created=0),
        dict(uid=0, created=1 << 32),
    ):
        with pytest.raises(ValueError):
            Message(text="x", **bad)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="at least one byte"):
        encode_message(Message(1, 0, ""))
    with pytest.raises(UnicodeEncodeError):
        encode_message(Message(1, 0, "\ud800"))  # a lone surrogate is not text


def test_uids_are_64_bits_and_injectable() -> None:
    assert 0 <= new_uid() < 1 << 64
    a, b = random.Random(1), random.Random(1)
    assert new_uid(a.getrandbits) == new_uid(b.getrandbits)


def test_the_maximum_text_parameter() -> None:
    assert max_text_param() == (0x10, b"\x10\x00")
    assert max_text_param(1024) == (0x10, b"\x04\x00")
    for bad in (0, 4097):
        with pytest.raises(ValueError):
            max_text_param(bad)
    assert peer_max_text([]) == 4096  # absent: 4096 (spec 10.1)
    assert peer_max_text([(0x20, b"x"), (0x10, b"\x04\x00")]) == 1024
    assert peer_max_text([(0x90, b"\x00\x80")]) == 128  # critical bit set: same parameter
    for bad in ([(0x10, b"\x04")], [(0x10, b"\x00\x00")], [(0x10, b"\x10\x01")]):
        with pytest.raises(ValueError):
            peer_max_text(bad)
