# SPDX-License-Identifier: AGPL-3.0-or-later
"""When a nightly build goes out, and the question before a change on the air (decision 0167)."""

from pathlib import Path

import pytest

from tools.ci import on_the_air
from tools.ci.on_the_air import why_not

TAGS = [("v0.2.0", "b"), ("v0.10.0", "d"), ("v0.3.0", "c"), ("nightly", "e")]


def test_somebody_has_answered_for_each_file_that_defines_what_goes_over_the_air() -> None:
    assert not on_the_air.changed(), "run: python -m tools.ci.on_the_air"
    assert on_the_air.main([]) == 0


def test_a_nightly_build_goes_out_while_main_talks_with_the_last_release() -> None:
    assert why_not("0.3.0", "f", TAGS) is None
    assert why_not("0.10.0", "f", TAGS) is None


def test_a_change_that_the_last_release_does_not_understand_needs_a_release() -> None:
    reason = why_not("0.11.0", "f", TAGS)
    assert reason is not None and "main needs a release" in reason


@pytest.mark.parametrize("head", ["d", "e"])
def test_what_can_be_downloaded_already_is_not_built_again(head: str) -> None:
    assert "nothing newer" in (why_not("0.3.0", head, TAGS) or "")


def test_without_a_release_there_is_no_nightly_build() -> None:
    assert why_not("0.3.0", "f", [("nightly", "e")]) == "there is no release yet"


def test_a_changed_definition_is_named_whatever_the_ends_of_line(tmp_path: Path) -> None:
    (tmp_path / "a").write_bytes(b"one\r\ntwo\r\n")
    (tmp_path / "same").write_bytes(b"one\ntwo\n")
    sha256 = on_the_air.digest(tmp_path / "same")
    stated = tmp_path / "on-the-air.toml"
    stated.write_text(f'talks_with = "0.3.0"\n[defined_by]\n"a" = "{sha256}"\n')
    assert on_the_air.changed(stated, tmp_path) == []
    (tmp_path / "a").write_bytes(b"three")
    assert on_the_air.changed(stated, tmp_path) == ["a"]
