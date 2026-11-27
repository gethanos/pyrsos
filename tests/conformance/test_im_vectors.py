# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Pyrsos-IM sections of the vector file against the IM codec (spec 10, T5.1)."""

from typing import Any

import pytest

from pyrsos.apps.im import ImRecordError, Message, decode_record, encode_message
from tests.golden import vectors


def expected_message(v: dict[str, Any]) -> Message:
    f = v["fields"]
    assert f["im_type"] == 1
    return Message(int(f["uid"], 16), f["created"], f["text"])


@pytest.mark.parametrize("vector", vectors()["im_records_valid"], ids=lambda v: v["id"])
def test_valid_im_record_both_ways(vector: dict[str, Any]) -> None:
    record = bytes.fromhex(vector["record_hex"])
    want = expected_message(vector)
    assert decode_record(record) == want
    assert encode_message(want) == record


@pytest.mark.parametrize("vector", vectors()["im_records_invalid"], ids=lambda v: v["id"])
def test_invalid_im_record_gets_its_reject_reason(vector: dict[str, Any]) -> None:
    with pytest.raises(ImRecordError) as caught:
        decode_record(bytes.fromhex(vector["record_hex"]))
    assert caught.value.reason == int(vector["expected_reject"], 16)


def test_every_reject_reason_of_the_vectors_is_covered() -> None:
    reasons = {int(v["expected_reject"], 16) for v in vectors()["im_records_invalid"]}
    assert reasons == {0x10, 0x11, 0x13}  # 0x12 needs a receiver maximum: unit tests
