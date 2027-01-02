# SPDX-License-Identifier: AGPL-3.0-or-later
"""The modem library and the waveforms it makes (T7.2; decisions 0111, 0135)."""

import ctypes
import json
from array import array
from pathlib import Path

import pytest

from pyrsos.adapters.datac import codec2 as binding
from pyrsos.adapters.datac.codec2 import (
    SAMPLE_BYTES,
    Codec2,
    Codec2Error,
    DatacMode,
    library_path,
    seconds,
    silence,
)
from tests.codec2 import needs_codec2

WAVEFORM = Path(__file__).with_name("datac_waveform.json")


def payload(mode: DatacMode, first: int = 0) -> bytes:
    return bytes((first + i * 7) % 256 for i in range(mode.payload_bytes))


@needs_codec2
@pytest.mark.parametrize("mode", DatacMode)
def test_a_payload_comes_back_exactly_whatever_the_pieces(mode: DatacMode) -> None:
    library = Codec2()
    sender, receiver = library.modem(mode), library.modem(mode)
    burst = sender.modulate(payload(mode))
    assert len(burst) == sender.burst_samples * SAMPLE_BYTES
    audio = silence(3_000) + burst + silence(8_000) + sender.modulate(payload(mode, 9))
    audio += silence(8_000)
    found = []
    for at in range(0, len(audio), 1_402):
        found += receiver.receive(audio[at : at + 1_402])
    assert [r.payload for r in found] == [payload(mode), payload(mode, 9)]
    assert found[0].end_sample < found[1].end_sample <= len(audio) // SAMPLE_BYTES
    for modem in (sender, receiver, receiver):  # closing twice does no harm
        modem.close()


@needs_codec2
def test_receivers_of_several_modes_take_only_their_own() -> None:
    library = Codec2()
    audio = silence(4_000)
    for mode in DatacMode:
        audio += library.modem(mode).modulate(payload(mode)) + silence(6_000)
    for mode in DatacMode:
        assert [r.payload for r in library.modem(mode).receive(audio)] == [payload(mode)]


@needs_codec2
@pytest.mark.parametrize("mode", DatacMode)
def test_the_waveform_is_the_one_that_was_evaluated(mode: DatacMode) -> None:
    """Every 97th sample of a known burst, within the rounding a compiler or a
    processor may change (decisions 0111, 0135)."""
    known = json.loads(WAVEFORM.read_text())[mode.name]
    samples = array("h", Codec2().modem(mode).modulate(payload(mode)))
    assert len(samples) == known["samples"]
    assert all(abs(a - b) <= 2 for a, b in zip(samples[::97], known["every_97th"], strict=True))


@needs_codec2
def test_a_payload_of_another_size_is_refused() -> None:
    with pytest.raises(ValueError, match="takes 126 bytes"):
        Codec2().modem(DatacMode.DATAC3).modulate(b"short")


@pytest.mark.parametrize(
    ("system", "machine", "name"),
    [
        ("darwin", "arm64", "pyrsos-modem-darwin-arm64.dylib"),
        ("linux", "aarch64", "pyrsos-modem-linux-aarch64.so"),
        ("linux", "x86_64", "pyrsos-modem-linux-x86_64.so"),
        ("win32", "AMD64", "pyrsos-modem-win32-AMD64.dll"),
    ],
)
def test_the_library_is_the_one_that_came_for_this_platform(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, system: str, machine: str, name: str
) -> None:
    assert (binding.SHIPPED / name).exists()
    monkeypatch.delenv("PYRSOS_CODEC2", raising=False)
    monkeypatch.setattr(binding, "SHIPPED", tmp_path)
    monkeypatch.setattr(binding.sys, "platform", system)
    monkeypatch.setattr(binding.platform, "machine", lambda: machine)
    monkeypatch.setattr(binding, "_64_BIT", True)
    assert library_path() is None
    with pytest.raises(Codec2Error, match=f"no modem library for {system} on {machine}"):
        Codec2()
    shipped = tmp_path / name
    shipped.touch()
    assert library_path() == str(shipped)
    monkeypatch.setattr(binding, "_64_BIT", False)  # a 32-bit system on a 64-bit kernel
    assert library_path() is None


def test_a_library_of_the_operators_own_comes_first(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYRSOS_CODEC2", "/nowhere/pyrsos-modem.so")
    assert library_path() == "/nowhere/pyrsos-modem.so"
    with pytest.raises(Codec2Error, match="/nowhere/pyrsos-modem.so is no modem library"):
        Codec2()


class FakeLibrary:
    """What the binding asks of the library before it has a modem."""

    def __init__(self, interface: int, payload_bytes: int = 0, opens: bool = True) -> None:
        for name in ("burst_samples", "modulate", "samples_needed", "receive", "in_burst"):
            setattr(self, f"pyrsos_modem_{name}", _Function(0))
        self.pyrsos_modem_snr_db = _Function(0.0)
        self.pyrsos_modem_interface = _Function(interface)
        self.pyrsos_modem_payload_bytes = _Function(payload_bytes)
        self.pyrsos_modem_open = _Function(1 if opens else None)
        self.pyrsos_modem_close = _Function(None)


class _Function:
    def __init__(self, result: object) -> None:
        self.result, self.calls = result, 0

    def __call__(self, *args: object) -> object:
        self.calls += 1
        return self.result


def test_another_library_and_one_with_other_modes_are_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def library(fake: FakeLibrary) -> Codec2:
        monkeypatch.setattr(ctypes, "CDLL", lambda path: fake)
        return Codec2("fake")

    with pytest.raises(Codec2Error, match="interface 2, needs 1"):
        library(FakeLibrary(2))
    with pytest.raises(Codec2Error, match="has no DATAC4"):
        library(FakeLibrary(1, opens=False)).modem(DatacMode.DATAC4)
    other = FakeLibrary(1, payload_bytes=98)
    with pytest.raises(Codec2Error, match="DATAC3 carries 98 bytes"):
        library(other).modem(DatacMode.DATAC3)
    assert other.pyrsos_modem_close.calls == 1
    codec2 = FakeLibrary(1)  # as a distribution's codec2, which has none of these functions
    del codec2.pyrsos_modem_open
    with pytest.raises(Codec2Error, match="fake is no modem library of Pyrsos"):
        library(codec2)


def test_audio_lengths() -> None:
    assert seconds(silence(12_000)) == 1.5
