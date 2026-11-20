# SPDX-License-Identifier: AGPL-3.0-or-later
"""Runs the frame vectors of vectors/pyrsos-v1-vectors.json against a codec (spec 14).

Spec 14 makes the file normative: a conforming implementation "reproduces every
valid vector byte for byte" and "rejects every invalid vector as stated". The
runner checks exactly that, against any object that implements the Guide 6.2
``Codec`` contract, and returns problems as text instead of stopping at the
first one, so a single run reports every disagreement.

Expected frames are built from the JSON fields by tests/golden.py, never by the
codec under test (spec 14.1).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from tests.golden import ctx_sim, expectation, frame, vectors

if TYPE_CHECKING:
    from pyrsos.codec import Codec, DecodeAction, DecodeContext


@dataclass(frozen=True)
class Outcome:
    """What a decoder does with an invalid vector."""

    action: str  # "discard", "error", or "decodes" (rejected later by a state machine)
    error_code: int | None = None
    owner: str | None = None  # for "decodes": who rejects it, and where


# Every `expected` string in the file, and what it means for the codec. A new
# string fails the run until it is added here (spec 14.1: the file wins).
OUTCOMES: dict[str, Outcome] = {
    "discard": Outcome("discard"),
    "discard silently": Outcome("discard"),
    "discard; ERROR 0x0003": Outcome("error", 0x0003),
    "initiator fails setup": Outcome("decodes", owner="initiator machine, spec 6.4 (T3.1)"),
}

# Spec 5.4 steps that enforce a rule stated in another section: step 4 checks
# the type against its envelope range (5.5), step 5 the reserved flags (5.3).
_STEP_ENFORCES = {"5.4/4": "5.5", "5.4/5": "5.3"}


def spec_rules(spec_rule: str) -> set[str]:
    """The vector's `spec_rule` as rule strings: "5.3, 5.4 step 5" -> {"5.3", "5.4/5"}."""
    return {re.sub(r"^(\d+\.\d+) step (\d+)$", r"\1/\2", p.strip()) for p in spec_rule.split(",")}


def rule_agrees(rule: str, spec_rule: str) -> bool:
    """Whether the codec's DecodeError.rule names the rule the vector cites."""
    rules = spec_rules(spec_rule)
    return rule in rules or _STEP_ENFORCES.get(rule) in rules


def _decode(codec: Codec, data: bytes, ctx: DecodeContext) -> tuple[Any, Any]:
    from pyrsos.codec import DecodeError

    try:
        return codec.decode(data, ctx), None
    except DecodeError as e:
        return None, e


def check_valid(codec: Codec, vector: dict[str, Any], ctx: DecodeContext) -> list[str]:
    """Problems with one valid vector: decode to the fields, encode to the bytes."""
    vid, data, want = vector["id"], frame(vector), expectation(vector)
    problems = []
    got, err = _decode(codec, data, ctx)
    if err is not None:
        problems.append(f"{vid}: decode raised {err!r}")
    elif got != want:
        problems.append(f"{vid}: decoded {got!r}, fields say {want!r}")
    try:
        encoded = codec.encode(want)
    except ValueError as e:
        problems.append(f"{vid}: encode of the fields raised {e!r}")
    else:
        if encoded != data:
            problems.append(
                f"{vid}: encoded {encoded.hex().upper()}, file has {vector['frame_hex']}"
            )
    return problems


def _action_name(action: DecodeAction) -> str:
    return "error" if action.name == "ERROR" else "discard"


def check_invalid(codec: Codec, vector: dict[str, Any], ctx: DecodeContext) -> list[str]:
    """Problems with one invalid vector: the stated outcome, under the cited rule."""
    vid, data = vector["id"], frame(vector)
    outcome = OUTCOMES.get(vector["expected"])
    if outcome is None:
        return [f"{vid}: unknown expected outcome {vector['expected']!r}; add it to OUTCOMES"]
    got, err = _decode(codec, data, ctx)
    if outcome.action == "decodes":
        if err is not None:
            return [f"{vid}: must decode for the {outcome.owner}, but raised {err!r}"]
        if codec.encode(got) != data:
            return [f"{vid}: decodes but does not re-encode byte for byte"]
        return []
    if err is None:
        return [f"{vid}: accepted as {got!r}; expected {vector['expected']!r}"]
    problems = []
    if (_action_name(err.action), err.error_code) != (outcome.action, outcome.error_code):
        problems.append(f"{vid}: {err!r}; expected {vector['expected']!r}")
    if not rule_agrees(err.rule, vector["spec_rule"]):
        problems.append(f"{vid}: rejected under {err.rule}, vector cites {vector['spec_rule']}")
    return problems


def run_frames(codec: Codec, ctx: DecodeContext | None = None) -> list[str]:
    """Every problem with every frame vector in the file (empty when conforming)."""
    ctx = ctx or ctx_sim()
    data = vectors()
    problems: list[str] = []
    for v in data["frames_valid"]:
        problems += check_valid(codec, v, ctx)
    for v in data["frames_invalid"]:
        problems += check_invalid(codec, v, ctx)
    return problems
