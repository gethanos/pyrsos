# SPDX-License-Identifier: AGPL-3.0-or-later
"""Codec conformance tests of spec 14.4, one test per catalogue ID (Guide 7.1).

Each test is a single test node, because CI gate 7 requires exactly one test
per ID; cases inside a test are checked in a loop and named in the message.
"""

import pytest

import pyrsos.codec.crc32c as crcmod
from pyrsos.codec import DecodeAction, DecodeError, crc_ok, decode_callsign
from tests.golden import by_id, discovery_callsign_bytes, frame


@pytest.mark.conformance("C01")
def test_C01_crc_check_value() -> None:
    # spec 4.3 / 14.4 C01: CRC-32C of ASCII "123456789" is 0xE3069283, on every path.
    data = b"123456789"
    assert crcmod.crc32c(data) == 0xE3069283
    assert crcmod.crc32c_python(data) == 0xE3069283
    accel = crcmod.load_accelerator()
    if accel is not None:
        assert accel(data, 0) == 0xE3069283


# spec 14.4 C06: length 0 or 13, "//", leading "/", lowercase. Each list entry is
# (case, callsign bytes); the X-CALLSIGN vectors add the normative frames.
C06_CASES = [
    ("length 0", b""),
    ("length 13", b"SV1TEUABCDEFG"),
    ("double slash", b"SV1TEU//P"),
    ("leading slash", b"/SV1TEU"),
    ("trailing slash", b"SV1TEU/"),
    ("lowercase", b"sv1teu"),
]
C06_VECTORS = [
    "X-CALLSIGN-LOWER-001",
    "X-CALLSIGN-LONG-001",
    "X-CALLSIGN-SLASH-001",
    "X-CALLSIGN-EDGE-001",
]


@pytest.mark.conformance("C06")
def test_C06_invalid_callsigns_rejected() -> None:
    cases = list(C06_CASES)
    for vid in C06_VECTORS:
        data = frame(by_id(vid))
        # The vector is otherwise intact: only the callsign can be the reason.
        assert crc_ok(data), vid
        src, _dst = discovery_callsign_bytes(data)
        cases.append((vid, src))
    for name, raw in cases:
        with pytest.raises(DecodeError) as exc:
            decode_callsign(raw)
        assert exc.value.rule == "4.1", name
        assert exc.value.action is DecodeAction.DISCARD, name
