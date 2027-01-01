# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the icons say on a Linux desktop (decision 0165)."""

import subprocess
from pathlib import Path

import pytest

from pyrsos import linux_desktop


def test_the_language_is_the_first_that_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in linux_desktop.LANGUAGE:
        monkeypatch.delenv(name, raising=False)
    assert linux_desktop.language() == ""
    monkeypatch.setenv("LANG", "es_ES.UTF-8")
    assert linux_desktop.language() == "es"
    monkeypatch.setenv("LC_ALL", "el_GR.UTF-8")
    assert linux_desktop.language() == "el"


def test_it_notifies_and_a_desktop_without_that_stops_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", lambda command, **_: sent.append(command))
    with linux_desktop.Tray(Path("icon"), "Pyrsos", [], ("Exit", lambda: None)) as tray:
        tray.notify("The station is running", "It goes on")
    linux_desktop.say("why", error=True)
    assert sent[0][0] == "notify-send" and sent[0][-2:] == ["The station is running", "It goes on"]
    assert "--urgency=critical" in sent[1] and sent[1][-2:] == ["Pyrsos", "why"]

    def missing(*_: object, **__: object) -> None:
        raise FileNotFoundError

    monkeypatch.setattr(subprocess, "run", missing)
    linux_desktop.say("why")
