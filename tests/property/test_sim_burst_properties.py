# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pyrsos-SIM bursts: exact round trip and a decoder that only raises BurstError (T2.3)."""

from hypothesis import assume, given
from hypothesis import strategies as st

from pyrsos.adapters.sim import BurstError, DataBurst, decode_burst, encode_burst, profile

frames = st.lists(st.binary(min_size=1, max_size=profile.MTU), min_size=1, max_size=8)


@given(st.sampled_from([0, 1, 2]), frames)
def test_data_bursts_round_trip_exactly(mode: int, fs: list[bytes]) -> None:
    size = 3 + sum(2 + len(f) for f in fs)
    assume(profile.airtime_ms(size, mode) <= profile.MAX_BURST_MS)  # fits 10 s (A.1)
    burst = DataBurst(mode, tuple(fs))
    raw = encode_burst(burst)
    assert len(raw) == size
    assert decode_burst(raw) == burst


@given(st.binary(max_size=600))
def test_decoder_accepts_only_what_reencodes(data: bytes) -> None:
    try:
        burst = decode_burst(data)
    except BurstError:
        return
    try:
        assert encode_burst(burst) == data
    except BurstError:
        # The decoder does not check airtime: a valid layout may still be too
        # long for its mode, and only the sender's encoder refuses it.
        assert isinstance(burst, DataBurst)
