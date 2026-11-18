# SPDX-License-Identifier: AGPL-3.0-or-later
"""CRC-32C (spec 4.3): both implementations against the vectors (Guide 2, T1.2)."""

import sys
from collections.abc import Callable, Iterator
from types import ModuleType

import pytest

import pyrsos.codec.crc32c as crcmod
from pyrsos.codec import append_crc, crc_ok
from pyrsos.codec.constants import CRC32C_CHECK, CRC32C_POLY_REFLECTED, CRC_SIZE
from tests.golden import by_id, frame, vectors


def bitwise_crc32c(data: bytes) -> int:
    """Independent bit-at-a-time reference straight from the spec 4.3 parameters."""
    crc = 0xFFFFFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ CRC32C_POLY_REFLECTED if crc & 1 else crc >> 1
    return crc ^ 0xFFFFFFFF


@pytest.fixture(params=["python", "crc32c"])
def backend(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Run a test once per implementation, through the public functions."""
    if request.param == "python":
        monkeypatch.setattr(crcmod, "_ACCELERATOR", None)
    else:
        accel = crcmod.load_accelerator()
        if accel is None:
            pytest.skip("optional crc32c package not installed")
        monkeypatch.setattr(crcmod, "_ACCELERATOR", accel)
    yield request.param


def test_backend_is_accelerated_when_dev_dependencies_are_installed() -> None:
    # The dev group installs crc32c, so CI exercises the accelerated default path.
    pytest.importorskip("crc32c")
    assert crcmod.BACKEND == "crc32c"


def test_table_matches_bitwise_reference() -> None:
    for n in range(256):
        crc = n
        for _ in range(8):
            crc = (crc >> 1) ^ CRC32C_POLY_REFLECTED if crc & 1 else crc >> 1
        assert crcmod._TABLE[n] == crc


def test_check_value_from_vector_file(backend: str) -> None:
    check = vectors()["crc32c_check"]
    assert crcmod.crc32c(check["input_ascii"].encode("ascii")) == int(check["crc"], 16)
    assert int(check["crc"], 16) == CRC32C_CHECK


@pytest.mark.parametrize(
    "data",
    [b"", b"\x00", b"\xff", b"\x00" * 32, b"\xff" * 32, bytes(range(256)), b"Pyrsos SV1TEU"],
)
def test_matches_bitwise_reference(backend: str, data: bytes) -> None:
    assert crcmod.crc32c(data) == bitwise_crc32c(data)


def test_empty_input_is_zero(backend: str) -> None:
    assert crcmod.crc32c(b"") == 0


def test_continuation_equals_one_shot(backend: str) -> None:
    data = bytes(range(200))
    for cut in (0, 1, 7, 100, 199, 200):
        assert crcmod.crc32c(data[cut:], crcmod.crc32c(data[:cut])) == crcmod.crc32c(data)


@pytest.mark.parametrize("wrap", [bytes, bytearray, memoryview])
def test_accepts_buffer_types(backend: str, wrap: Callable[[bytes], object]) -> None:
    buf = wrap(b"123456789")
    assert isinstance(buf, bytes | bytearray | memoryview)
    assert crcmod.crc32c(buf) == CRC32C_CHECK


def test_every_valid_vector_has_a_good_crc(backend: str) -> None:
    for v in vectors()["frames_valid"]:
        assert crc_ok(frame(v)), v["id"]


def test_every_valid_vector_is_rebuilt_by_append_crc(backend: str) -> None:
    for v in vectors()["frames_valid"]:
        data = frame(v)
        assert append_crc(data[:-CRC_SIZE]) == data, v["id"]


def test_flipped_crc_vector_fails(backend: str) -> None:
    # X-CRC-001: spec 5.4 step 2, the probe with bit 0 of its last CRC byte flipped.
    bad = frame(by_id("X-CRC-001"))
    assert not crc_ok(bad)
    assert crc_ok(bad[:-1] + bytes([bad[-1] ^ 0x01]))  # undoing it restores the frame


def test_any_single_bit_error_is_detected(backend: str) -> None:
    good = frame(by_id("V-BEACON-001"))
    for i in range(len(good) * 8):
        damaged = bytearray(good)
        damaged[i // 8] ^= 1 << (i % 8)
        assert not crc_ok(damaged), i


@pytest.mark.parametrize("n", [0, 1, 2, 3])
def test_shorter_than_crc_never_passes(backend: str, n: int) -> None:
    assert not crc_ok(b"\x00" * n)


def test_crc_alone_is_crc_of_nothing(backend: str) -> None:
    assert crc_ok(b"\x00\x00\x00\x00")  # CRC-32C of zero bytes is 0


def test_append_crc_is_big_endian() -> None:
    assert append_crc(b"123456789")[-CRC_SIZE:] == bytes.fromhex("E3069283")


def test_crc_ok_accepts_memoryview_slices() -> None:
    data = bytearray(append_crc(b"123456789")) + b"tail"
    assert crc_ok(memoryview(data)[:-4])


# Accelerator selection: a missing, incomplete or wrong package leaves the pure path.


def _fake(name: str, fn: object, monkeypatch: pytest.MonkeyPatch) -> str:
    mod = ModuleType(name)
    if fn is not None:
        mod.crc32c = fn  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, name, mod)
    return name


def test_load_accelerator_missing_module() -> None:
    assert crcmod.load_accelerator("pyrsos_no_such_crc_module") is None


def test_load_accelerator_module_without_function(monkeypatch: pytest.MonkeyPatch) -> None:
    assert crcmod.load_accelerator(_fake("fake_crc_none", None, monkeypatch)) is None


def test_load_accelerator_rejects_wrong_results(monkeypatch: pytest.MonkeyPatch) -> None:
    name = _fake("fake_crc_zero", lambda data, value=0: 0, monkeypatch)
    assert crcmod.load_accelerator(name) is None


def test_load_accelerator_rejects_wrong_continuation(monkeypatch: pytest.MonkeyPatch) -> None:
    # Right one-shot check value but ignores ``value``: continuation would be wrong.
    name = _fake("fake_crc_nocont", lambda data, value=0: crcmod.crc32c_python(data), monkeypatch)
    assert crcmod.load_accelerator(name) is None


def test_load_accelerator_survives_a_raising_module(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(data: bytes, value: int = 0) -> int:
        raise RuntimeError("broken native module")

    assert crcmod.load_accelerator(_fake("fake_crc_boom", boom, monkeypatch)) is None


def test_load_accelerator_accepts_a_correct_module(monkeypatch: pytest.MonkeyPatch) -> None:
    name = _fake("fake_crc_ok", crcmod.crc32c_python, monkeypatch)
    accel = crcmod.load_accelerator(name)
    assert accel is not None
    assert accel(b"123456789", 0) == CRC32C_CHECK
