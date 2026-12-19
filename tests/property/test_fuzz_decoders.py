# SPDX-License-Identifier: AGPL-3.0-or-later
"""Structured fuzzing of every decoder (Guide 7.3; gate M1, spec 15.2; T1.8).

Each test feeds one decoder inputs from three sources: arbitrary bytes,
frames resealed with a valid CRC around a random or damaged payload (so the
input reaches the body parser instead of dying at step 2), and golden
vectors with one or more bytes changed and the CRC recomputed.

For every input the oracle is the same:

- the decoder returns or raises DecodeError, nothing else;
- what it returns re-encodes to the same bytes;
- its peak allocation stays within ALLOC_BASE + ALLOC_PER_BYTE * input length,
  so no declared length or count can make it allocate beyond the input
  (decision 0014).

The case count per decoder is PYRSOS_FUZZ_EXAMPLES: 1,000 in CI, 100,000 in
the nightly job and for the M1 gate. A failure found here becomes an
``@example`` on the test that found it, with the minimal input.
"""

import os
import tracemalloc
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from hypothesis import HealthCheck, event, example, given, settings
from hypothesis import strategies as st
from hypothesis.control import currently_in_test_context

from pyrsos.apps.im import ImRecordError, decode_record, encode_message
from pyrsos.codec import (
    DecodeError,
    DiscoveryHeader,
    SessionHeader,
    append_crc,
    decode_body,
    decode_callsign,
    decode_envelope,
    decode_frame,
    encode_body,
    encode_envelope,
)
from pyrsos.codec.crc32c import crc32c
from pyrsos.codec.registry import Envelope, FrameType
from pyrsos.codec.tlv import (
    decode_beacon_tlvs,
    decode_plain_tlvs,
    encode_beacon_tlvs,
    encode_plain_tlvs,
    is_app_parameter,
    split_tlvs,
)
from tests.golden import ctx_sim, frame, vectors
from tests.roundtrip import assert_round_trip, carries_profile_0

FUZZ_EXAMPLES = int(os.environ.get("PYRSOS_FUZZ_EXAMPLES", "1000"))
fuzz = settings(
    max_examples=FUZZ_EXAMPLES,
    deadline=500,  # ms per case; a hang fails the test
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)

# Allocation bound (decision 0014): a fixed allowance for the result objects
# and the interpreter, plus a per-byte allowance for the objects one input
# byte can produce (a 2-byte TLV becomes a Tlv object and its value). The
# largest declared length on the wire (a 16-bit count or length) would need
# 64 KiB or more, far above this bound for any frame up to the MTU.
ALLOC_BASE = 4096
ALLOC_PER_BYTE = 128

CTX = ctx_sim()
VALID = [frame(v) for v in vectors()["frames_valid"]]


def _with_profile_0() -> bytes:
    """A valid frame from the vectors whose Pyrsos-SIM profile reference is turned
    into 0x0000, CRC fixed: it decodes but must never encode (decision 0081). The
    nightly found one by chance; this keeps every run checking it."""
    for data in VALID:
        at = data.find(bytes.fromhex("800101"))  # profile 0x8001, version 1
        if at > 0:
            b = bytearray(data)
            b[at : at + 2] = b"\x00\x00"
            b[-4:] = crc32c(bytes(b[:-4])).to_bytes(4, "big")
            return bytes(b)
    raise AssertionError("no vector names profile 0x8001")


WITH_PROFILE_0 = _with_profile_0()
DISCOVERY_TYPES = sorted(t for t in FrameType if t.envelope is Envelope.DISCOVERY)
SESSION_TYPES = sorted(t for t in FrameType if t.envelope is Envelope.SESSION)


@pytest.fixture(scope="module", autouse=True)
def _tracing() -> Iterator[None]:
    tracemalloc.start()
    yield
    tracemalloc.stop()


def bounded(decoder: Callable[..., Any], data: bytes, *args: Any) -> Any:
    """``decoder(data, *args)``; asserts DecodeError or a bounded allocation.

    Returns the result, or None when the decoder rejected the input.
    """
    tracemalloc.reset_peak()
    base = tracemalloc.get_traced_memory()[0]
    try:
        result = decoder(data, *args)
    except DecodeError as e:
        result = None
        outcome = f"rejected {e.rule}"
    else:
        outcome = "accepted"
    if currently_in_test_context():
        event(outcome)  # --hypothesis-show-statistics shows the spread of outcomes
    peak = tracemalloc.get_traced_memory()[1] - base
    limit = ALLOC_BASE + ALLOC_PER_BYTE * len(data)
    assert peak <= limit, f"{decoder.__name__} allocated {peak} bytes for {len(data)} input bytes"
    return result


# ---------------------------------------------------------------- inputs


@st.composite
def damaged_vectors(draw: st.DrawFn) -> bytes:
    """A golden frame with 1-4 bytes changed, inserted or cut, CRC recomputed."""
    data = bytearray(draw(st.sampled_from(VALID))[:-4])
    for _ in range(draw(st.integers(1, 4))):
        where = draw(st.integers(0, len(data)))
        how = draw(st.sampled_from(["set", "insert", "cut", "truncate"]))
        if how == "insert":
            data.insert(where, draw(st.integers(0, 255)))
        elif how == "truncate":
            del data[where:]
        elif where < len(data):
            if how == "set":
                data[where] = draw(st.integers(0, 255))
            else:
                del data[where]
    return append_crc(bytes(data))


callsigns = st.sampled_from(["SV1TEU", "QD1ABC", "QK1A", "SV1TEU/P", "VK2/QG4XY/MM"])
payloads = st.binary(max_size=300)


@st.composite
def discovery_frames(draw: st.DrawFn) -> bytes:
    ftype = draw(st.sampled_from(DISCOVERY_TYPES))
    dst = None if ftype is FrameType.BEACON else draw(callsigns)
    header = DiscoveryHeader(ftype, draw(st.integers(0, 0xFFFF)), draw(callsigns), dst)
    return encode_envelope(header, draw(payloads))


@st.composite
def session_frames(draw: st.DrawFn) -> bytes:
    ftype = draw(st.sampled_from(SESSION_TYPES))
    header = SessionHeader(
        ftype,
        draw(st.integers(0, 0xFFFFFFFF)),
        draw(st.integers(0, 0xFFFF)),
        draw(st.booleans()),
        draw(st.booleans()),
    )
    return encode_envelope(header, draw(payloads))


any_frame = st.one_of(
    st.binary(max_size=300), damaged_vectors(), discovery_frames(), session_frames()
)


# ---------------------------------------------------------------- decoders


@fuzz
@given(st.binary(max_size=24))
def test_fuzz_decode_callsign(data: bytes) -> None:
    text = bounded(decode_callsign, data)
    if text is not None:
        assert text.encode("ascii") == data


@fuzz
@given(any_frame)
def test_fuzz_decode_envelope(data: bytes) -> None:
    raw = bounded(decode_envelope, data, CTX)
    if raw is not None:
        assert encode_envelope(raw.header, bytes(raw.payload)) == data


@fuzz
@given(st.one_of(damaged_vectors(), discovery_frames()))
@example(WITH_PROFILE_0)
def test_fuzz_decode_frame_discovery(data: bytes) -> None:
    decoded = bounded(decode_frame, data, CTX)
    if decoded is not None:
        assert_round_trip(decoded, data)


@fuzz
@given(st.one_of(damaged_vectors(), session_frames()))
def test_fuzz_decode_frame_session(data: bytes) -> None:
    decoded = bounded(decode_frame, data, CTX)
    if decoded is not None:
        assert_round_trip(decoded, data)


@fuzz
@given(st.sampled_from(sorted(FrameType)), st.binary(max_size=2048))
# A channel opened for application profile 0x0000: it decodes but never encodes
# (decision 0081), and the body-level round trip once failed on it.
@example(FrameType.CHANNEL_OPEN, b"\x00\x00\x00\x00")
def test_fuzz_decode_body(ftype: FrameType, payload: bytes) -> None:
    # Without the envelope's size limit, so linear allocation is tested on
    # payloads up to 2 KiB for every frame type.
    body = bounded(lambda d: decode_body(ftype, memoryview(d)), payload)
    if body is None:
        return
    if carries_profile_0(body):
        with pytest.raises(ValueError, match="0x0000"):
            encode_body(ftype, body)
    else:
        assert encode_body(ftype, body) == payload


@st.composite
def tlv_lists(draw: st.DrawFn) -> bytes:
    """Well-formed TLV lists (many known types, locators, profile lists), sometimes
    with one byte changed, so the decoders see valid structure and near misses."""
    known = st.sampled_from([0x01, 0x02, 0x03, 0x10, 0x3F, 0x81, 0x82, 0x83, 0x90])
    values = st.one_of(
        st.binary(max_size=12),
        st.sampled_from([b"KM18", b"KM18LA", b"JN58TD72", b"KM18LA00XX", b"\x80\x01\x01"]),
    )
    pairs = draw(st.lists(st.tuples(st.one_of(known, st.integers(0, 255)), values), max_size=12))
    data = bytearray(b"".join(bytes([t, len(v)]) + v for t, v in pairs))
    if data and draw(st.booleans()):
        data[draw(st.integers(0, len(data) - 1))] = draw(st.integers(0, 255))
    return bytes(data)


@fuzz
@given(st.one_of(st.binary(max_size=2048), tlv_lists()))
# A beacon's link profile list naming profile 0x0000: it decodes but never encodes
# (decision 0081), and the TLV round trip once failed on it.
@example(b"\x02\x03\x00\x00\x00")
def test_fuzz_tlv_decoders(data: bytes) -> None:
    parts = bounded(lambda d: split_tlvs(memoryview(d)), data)
    beacon = bounded(lambda d: decode_beacon_tlvs(memoryview(d)), data)
    params = bounded(lambda d: decode_plain_tlvs(memoryview(d), is_app_parameter), data)
    session = bounded(lambda d: decode_plain_tlvs(memoryview(d)), data)
    if parts is not None:
        assert b"".join(bytes([t, len(v)]) + bytes(v) for t, v in parts) == data
    if beacon is not None and carries_profile_0(beacon):
        with pytest.raises(ValueError, match="0x0000"):
            encode_beacon_tlvs(beacon)
    elif beacon is not None:
        assert encode_beacon_tlvs(beacon) == data
    if params is not None:
        assert encode_plain_tlvs(params, is_app_parameter) == data
    if session is not None:
        assert encode_plain_tlvs(session) == data


def test_the_bound_catches_a_declared_length_allocation() -> None:
    # The oracle must fail a decoder that trusts a 16-bit length field.
    def trusting(data: bytes) -> bytes:
        return bytes(int.from_bytes(data[:2], "big"))

    with pytest.raises(AssertionError, match="allocated"):
        bounded(trusting, b"\xff\xff" + bytes(254))


# ---------------------------------------------------------- Pyrsos-IM (T5.1)


@st.composite
def im_records(draw: st.DrawFn) -> bytes:
    """MESSAGE records with valid or broken text, sometimes with one byte changed."""
    text = draw(
        st.one_of(
            st.text(max_size=64).map(lambda t: t.encode("utf-8", "surrogatepass")),
            st.binary(max_size=64),
        )
    )
    data = bytearray(
        bytes([draw(st.sampled_from([1, 1, 1, 2, 0]))])
        + draw(st.binary(min_size=12, max_size=12))
        + text
    )
    if draw(st.booleans()):
        data[draw(st.integers(0, len(data) - 1))] = draw(st.integers(0, 255))
    return bytes(data)


@fuzz
@given(st.one_of(st.binary(max_size=4200), im_records()), st.integers(1, 4096))
def test_fuzz_im_record_decoder(data: bytes, max_text: int) -> None:
    try:
        message = decode_record(data, max_text)
    except ImRecordError:
        return
    assert encode_message(message, max_text) == data
