# SPDX-License-Identifier: AGPL-3.0-or-later
"""Envelope round trip and robustness on arbitrary bytes (T1.3; full fuzzing in T1.8)."""

from hypothesis import given
from hypothesis import strategies as st

from pyrsos.codec import (
    DecodeError,
    DiscoveryHeader,
    Header,
    SessionHeader,
    decode_envelope,
    encode_envelope,
)
from pyrsos.codec.constants import CALLSIGN_MAX_LEN
from pyrsos.codec.registry import Envelope, FrameType
from tests.golden import ctx_sim

CTX = ctx_sim()

part = st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", min_size=1, max_size=12)
callsign = (
    st.lists(part, min_size=1, max_size=3)
    .map("/".join)
    .filter(lambda s: len(s) <= CALLSIGN_MAX_LEN)
)
seq = st.integers(0, 0xFFFF)
discovery_types = st.sampled_from([t for t in FrameType if t.envelope is Envelope.DISCOVERY])
session_types = st.sampled_from([t for t in FrameType if t.envelope is Envelope.SESSION])


@st.composite
def discovery_headers(draw: st.DrawFn) -> Header:
    t = draw(discovery_types)
    dst = draw(callsign) if t is not FrameType.BEACON else draw(st.none() | callsign)
    return DiscoveryHeader(t, draw(seq), draw(callsign), dst)


session_headers = st.builds(
    SessionHeader, session_types, st.integers(0, 0xFFFFFFFF), seq, st.booleans(), st.booleans()
)


@given(discovery_headers() | session_headers, st.binary(max_size=80))
def test_decode_inverts_encode(header: Header, payload: bytes) -> None:
    data = encode_envelope(header, payload)
    raw = decode_envelope(data, CTX)
    assert raw.header == header
    assert bytes(raw.payload) == payload


@given(st.binary(max_size=300))
def test_arbitrary_bytes_never_raise_anything_but_decode_error(data: bytes) -> None:
    try:
        raw = decode_envelope(data, CTX)
    except DecodeError:
        return
    assert encode_envelope(raw.header, bytes(raw.payload)) == data
