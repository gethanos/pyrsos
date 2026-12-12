# SPDX-License-Identifier: AGPL-3.0-or-later
"""The demo smoke test's port choice (tools/ci/demo_smoke.py)."""

import random
import socket

import pytest

from tools.ci import demo_smoke as smoke


def test_pair_is_free_and_below_every_dynamic_range() -> None:
    for seed in range(20):
        port = smoke.free_pair(random.Random(seed))
        assert port >= 20000 and port + 1 < 32768
        assert smoke.bindable(port) and smoke.bindable(port + 1)


def test_a_busy_port_is_skipped() -> None:
    first = smoke.free_pair(random.Random(1))
    with socket.socket() as held:
        held.bind(("127.0.0.1", first + 1))
        port = smoke.free_pair(random.Random(1))
    assert port != first
    assert smoke.bindable(port) and smoke.bindable(port + 1)


def test_no_free_pair_ends_with_a_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(smoke, "bindable", lambda port: False)
    with pytest.raises(SystemExit, match="no free pair of ports"):
        smoke.free_pair(random.Random(0))
