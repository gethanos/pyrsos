# SPDX-License-Identifier: AGPL-3.0-or-later
"""The whole vector file against the reference codec: C02 and every invalid vector (T1.6)."""

import re
from typing import Any

import pytest

from pyrsos.codec import (
    DecodeAction,
    DecodeContext,
    DecodeError,
    Frame,
    FrameCodec,
)
from pyrsos.codec.registry import FrameType
from tests.golden import ctx_sim, expectation, vectors
from tests.spec_text import section, spec_text
from tests.vector_runner import (
    OUTCOMES,
    check_invalid,
    check_valid,
    rule_agrees,
    run_frames,
    spec_rules,
)

CTX = ctx_sim()
CODEC = FrameCodec()

# Who consumes each top-level section of the file. A new section fails
# test_every_vector_section_has_an_owner until it is given one.
SECTION_OWNERS = {
    "spec": "metadata",
    "wire_version": "tests/unit/test_package.py",
    "licence": "metadata",
    "generated_by": "metadata",
    "context": "tests/golden.py (session vectors)",
    "crc32c_check": "C01, tests/unit/codec/test_crc32c.py",
    "frames_valid": "C02, this file",
    "frames_invalid": "this file",
    "callsign_order": "tests/unit/codec/test_callsign.py",
    "anti_replay": "tests/unit/transport/test_antireplay.py (T1.7)",
    "im_records_valid": "tests/conformance/test_im_vectors.py (T5.1)",
    "im_records_invalid": "tests/conformance/test_im_vectors.py (T5.1)",
}


@pytest.mark.conformance("C02")
def test_C02_every_valid_vector_byte_exact_both_ways() -> None:
    # spec 14 and 14.1: decode frame_hex to the fields, encode the fields to frame_hex.
    valid = vectors()["frames_valid"]
    problems = [p for v in valid for p in check_valid(CODEC, v, CTX)]
    assert problems == []
    assert {FrameType[v["fields"]["type"]] for v in valid} == set(FrameType)


@pytest.mark.parametrize("vector", vectors()["frames_invalid"], ids=lambda v: v["id"])
def test_invalid_vector_has_its_stated_outcome(vector: dict[str, Any]) -> None:
    assert check_invalid(CODEC, vector, CTX) == []


def test_whole_file_runs_clean() -> None:
    assert run_frames(CODEC) == []


def test_spec_14_counts_match_the_file() -> None:
    intro = section(spec_text(), "14. Conformance")
    m = re.search(r"(\d+) valid frames covering every frame type, (\d+) invalid frames", intro)
    assert m is not None
    data = vectors()
    assert (int(m[1]), int(m[2])) == (len(data["frames_valid"]), len(data["frames_invalid"]))


def test_vector_ids_are_unique() -> None:
    data = vectors()
    ids = [v["id"] for k in ("frames_valid", "frames_invalid") for v in data[k]]
    assert len(ids) == len(set(ids))


def test_every_expected_outcome_is_known() -> None:
    assert {v["expected"] for v in vectors()["frames_invalid"]} == set(OUTCOMES)


def test_every_vector_section_has_an_owner() -> None:
    assert set(vectors()) == set(SECTION_OWNERS)


# ------------------------------------------------- the runner catches faults


class _AcceptsAnything(FrameCodec):
    """Decodes invalid frames as if the body check did not exist."""

    def decode(self, data: bytes, ctx: DecodeContext) -> Frame:
        try:
            return super().decode(data, ctx)
        except DecodeError:
            return Frame(expectation(vectors()["frames_valid"][0]).header, None)  # type: ignore[arg-type]


class _FlipsLastByte(FrameCodec):
    def encode(self, frame: Frame) -> bytes:
        data = super().encode(frame)
        return data[:-1] + bytes([data[-1] ^ 1])


class _WrongRule(FrameCodec):
    def decode(self, data: bytes, ctx: DecodeContext) -> Frame:
        try:
            return super().decode(data, ctx)
        except DecodeError as e:
            raise DecodeError("9.9", e.action, e.error_code) from None


class _NeverErrors(FrameCodec):
    def decode(self, data: bytes, ctx: DecodeContext) -> Frame:
        try:
            return super().decode(data, ctx)
        except DecodeError as e:
            raise DecodeError(e.rule, DecodeAction.DISCARD) from None


def test_runner_reports_a_codec_that_accepts_invalid_frames() -> None:
    problems = run_frames(_AcceptsAnything())
    invalid = [v for v in vectors()["frames_invalid"] if v["expected"] != "initiator fails setup"]
    assert len([p for p in problems if "accepted as" in p]) == len(invalid)


def test_runner_reports_a_codec_that_encodes_wrong_bytes() -> None:
    problems = run_frames(_FlipsLastByte())
    assert len([p for p in problems if "encoded" in p]) == len(vectors()["frames_valid"])
    assert any("X-SESSION-HALF-001" in p and "re-encode" in p for p in problems)


def test_runner_reports_wrong_rules_and_a_missing_error() -> None:
    wrong = run_frames(_WrongRule())
    assert len([p for p in wrong if "rejected under 9.9" in p]) == len(
        [v for v in vectors()["frames_invalid"] if OUTCOMES[v["expected"]].action != "decodes"]
    )
    silent = run_frames(_NeverErrors())
    assert [p.split(":")[0] for p in silent] == ["X-CHANNEL-0-001"]


def test_runner_reports_decode_errors_on_valid_vectors_and_unknown_outcomes() -> None:
    class _RejectsAll(FrameCodec):
        def decode(self, data: bytes, ctx: DecodeContext) -> Frame:
            raise DecodeError("5.4/2", DecodeAction.DISCARD)

    problems = run_frames(_RejectsAll())
    assert len([p for p in problems if "decode raised" in p]) == len(vectors()["frames_valid"])
    assert any("X-SESSION-HALF-001: must decode" in p for p in problems)
    odd = dict(vectors()["frames_invalid"][0], expected="explode")
    assert "unknown expected outcome" in check_invalid(CODEC, odd, CTX)[0]


def test_runner_reports_fields_that_do_not_match() -> None:
    vector = dict(vectors()["frames_valid"][0])
    vector["fields"] = dict(vector["fields"], presence_ttl=1)
    problems = check_valid(CODEC, vector, CTX)
    assert len(problems) == 2  # decodes to other fields, and encodes to other bytes
    assert "fields say" in problems[0]

    class _RefusesEncode(FrameCodec):
        def encode(self, frame: Frame) -> bytes:
            raise ValueError("no")

    assert (
        "encode of the fields raised"
        in check_valid(_RefusesEncode(), vectors()["frames_valid"][0], CTX)[0]
    )


def test_spec_rule_parsing() -> None:
    assert spec_rules("5.4 step 8") == {"5.4/8"}
    assert spec_rules("5.3, 5.4 step 5") == {"5.3", "5.4/5"}
    assert spec_rules("12.2") == {"12.2"}
    assert rule_agrees("5.4/4", "5.5")  # step 4 enforces the envelope ranges of 5.5
    assert rule_agrees("5.4/5", "5.3")  # step 5 enforces the reserved flags of 5.3
    assert rule_agrees("7.2", "7.2")
    assert not rule_agrees("5.4/8", "7.2")
    assert not rule_agrees("5.4/4", "5.3")
