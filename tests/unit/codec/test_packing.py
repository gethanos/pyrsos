# SPDX-License-Identifier: AGPL-3.0-or-later
"""Packed records (spec 7.2)."""

import random
import tracemalloc
import zlib

import pytest

from pyrsos.codec.packing import TooLong, Unreadable, packed, unpacked
from tests.golden import vectors

REPORT = "Κατάσταση: ομαλή. Ρεύμα: όχι. Νερό: ναι. Δρόμοι: ανοιχτοί. Ανάγκες: καμία. ".encode()


def test_what_was_packed_is_there_again() -> None:
    for record in (REPORT, REPORT * 50, b"a" * 20_000, bytes(300)):
        data = packed(record)
        assert data is not None and len(data) < len(record)
        assert unpacked(data, len(record)) == record


def test_what_gets_no_shorter_stays_as_it_is() -> None:
    for record in (b"73", b"QSL", random.Random(1).randbytes(500), zlib.compress(REPORT * 9)):
        assert packed(record) is None


def test_the_vector_unpacks_to_its_record() -> None:
    (one,) = [v for v in vectors()["frames_valid"] if "unpacked_hex" in v["fields"]]
    record = bytes.fromhex(one["fields"]["unpacked_hex"])
    assert unpacked(bytes.fromhex(one["fields"]["record_hex"]), 4_096) == record


def test_every_way_to_pack_is_read() -> None:
    for level in (0, 1, 6):  # 0: as it is, in the stream
        pack = zlib.compressobj(level, zlib.DEFLATED, -15)
        assert unpacked(pack.compress(REPORT) + pack.flush(), 4_096) == REPORT


def test_no_more_is_unpacked_than_may_be() -> None:
    data = packed(bytes(50_000_000))
    assert data is not None and len(data) < 60_000
    tracemalloc.start()
    with pytest.raises(TooLong):
        unpacked(data, 20_000)
    assert tracemalloc.get_traced_memory()[1] < 200_000
    tracemalloc.stop()
    with pytest.raises(TooLong):
        unpacked(packed(bytes(20_001)) or b"", 20_000)


def test_what_is_not_one_whole_record_is_refused() -> None:
    data = packed(REPORT)
    assert data is not None
    empty = zlib.compressobj(9, zlib.DEFLATED, -15).flush()
    for bad in (data[:-1], data + b"x", b"", REPORT, empty):
        with pytest.raises(Unreadable):
            unpacked(bad, 20_000)
