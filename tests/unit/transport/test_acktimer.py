# SPDX-License-Identifier: AGPL-3.0-or-later
"""Record ACK timer (Guide 6.7; spec Appendix A.4: 6 s initial, 3 to 60 s, doubled per timeout)."""

import pytest

from pyrsos.transport.acktimer import AckTimer


def test_defaults_follow_appendix_a4(spec: str) -> None:
    t = AckTimer()
    assert (t.initial_ms, t.min_ms, t.max_ms) == (6000, 3000, 60000)
    assert "6 s, then adapted from measured round trips" in spec
    assert "bounded 3 to 60 s, doubled on each timeout" in spec
    assert t.timeout_ms() == 6000


def test_first_sample_sets_srtt_and_half_rttvar() -> None:
    t = AckTimer()
    t.on_sample(4000, retransmitted=False)
    assert (t.srtt, t.rttvar) == (4000.0, 2000.0)
    assert t.timeout_ms() == 4000 + 4 * 2000  # RFC 6298 2.2


def test_later_samples_smooth_with_rfc_6298_gains() -> None:
    t = AckTimer()
    t.on_sample(4000, retransmitted=False)
    t.on_sample(2000, retransmitted=False)
    # rttvar first, using the old srtt (RFC 6298 2.3)
    assert t.rttvar == pytest.approx(0.75 * 2000 + 0.25 * 2000)
    assert t.srtt == pytest.approx(0.875 * 4000 + 0.125 * 2000)
    assert t.timeout_ms() == int(t.srtt + 4 * t.rttvar)


def test_karn_rule_ignores_samples_of_retransmitted_bursts() -> None:
    t = AckTimer()
    t.on_timeout()
    t.on_sample(1000, retransmitted=True)
    assert t.srtt is None
    assert t.backoff == 1  # an ambiguous sample must not reset the backoff either


def test_timeout_doubles_until_the_cap_and_backoff_saturates() -> None:
    t = AckTimer()
    seen = []
    for _ in range(8):
        t.on_timeout()
        seen.append(t.timeout_ms())
    assert seen == [12000, 24000, 48000, 60000, 60000, 60000, 60000, 60000]
    assert t.backoff == 6


def test_valid_sample_resets_backoff() -> None:
    t = AckTimer()
    t.on_timeout()
    t.on_timeout()
    t.on_sample(5000, retransmitted=False)
    assert t.backoff == 0
    assert t.timeout_ms() == 5000 + 4 * 2500


@pytest.mark.parametrize(("rtt", "expected"), [(100, 3000), (40000, 60000)])
def test_timeout_is_bounded(rtt: int, expected: int) -> None:
    t = AckTimer()
    t.on_sample(rtt, retransmitted=False)
    if rtt == 100:
        for _ in range(20):
            t.on_sample(rtt, retransmitted=False)
    assert t.timeout_ms() == expected
