# SPDX-License-Identifier: AGPL-3.0-or-later
"""The binding to the codec2 library and the waveform it makes (T7.2, 0110, 0111)."""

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
    """Decision 0111: the profile depends on the waveform, not on a version of the
    library. Every 97th sample of a known burst, within the rounding a compiler
    or a processor may change."""
    known = json.loads(WAVEFORM.read_text())[mode.name]
    samples = array("h", Codec2().modem(mode).modulate(payload(mode)))
    assert len(samples) == known["samples"]
    assert all(abs(a - b) <= 2 for a, b in zip(samples[::97], known["every_97th"], strict=True))


@needs_codec2
def test_a_payload_of_another_size_is_refused() -> None:
    with pytest.raises(ValueError, match="takes 126 bytes"):
        Codec2().modem(DatacMode.DATAC3).modulate(b"short")


def test_a_missing_or_foreign_library_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYRSOS_CODEC2", "/nowhere/libcodec2.so")
    assert library_path() == "/nowhere/libcodec2.so"
    with pytest.raises(Codec2Error, match="nowhere"):
        Codec2()
    monkeypatch.delenv("PYRSOS_CODEC2")
    monkeypatch.setattr(binding.ctypes.util, "find_library", lambda name: None)
    with pytest.raises(Codec2Error, match="not installed"):
        Codec2()


class FakeLibrary:
    """What the binding asks of the library before it opens a modem."""

    def __init__(self, version: int, bits: int = 0, opens: bool = True) -> None:
        for name in (
            "freedv_get_n_tx_preamble_modem_samples",
            "freedv_get_n_tx_modem_samples",
            "freedv_get_n_tx_postamble_modem_samples",
            "freedv_rawdatapreambletx",
            "freedv_rawdatatx",
            "freedv_rawdatapostambletx",
            "freedv_nin",
            "freedv_rawdatarx",
            "freedv_get_rx_status",
            "freedv_get_modem_stats",
            "freedv_gen_crc16",
            "freedv_set_frames_per_burst",
        ):
            setattr(self, name, _Function(0))
        self.freedv_get_version = _Function(version)
        self.freedv_get_bits_per_modem_frame = _Function(bits)
        self.freedv_open = _Function(1 if opens else None)
        self.freedv_close = _Function(None)


class _Function:
    def __init__(self, result: object) -> None:
        self.result, self.calls = result, 0

    def __call__(self, *args: object) -> object:
        self.calls += 1
        return self.result


def test_an_old_library_and_one_with_other_modes_are_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def library(fake: FakeLibrary) -> Codec2:
        monkeypatch.setattr(ctypes, "CDLL", lambda path: fake)
        return Codec2("fake")

    with pytest.raises(Codec2Error, match="interface 14, needs 15"):
        library(FakeLibrary(14))
    with pytest.raises(Codec2Error, match="has no DATAC4"):
        library(FakeLibrary(15, opens=False)).modem(DatacMode.DATAC4)
    other = FakeLibrary(15, bits=800)
    with pytest.raises(Codec2Error, match="DATAC3 carries 98 bytes"):
        library(other).modem(DatacMode.DATAC3)
    assert other.freedv_close.calls == 1
    without_modes = FakeLibrary(15)
    del without_modes.freedv_rawdatatx
    with pytest.raises(Codec2Error, match="no codec2 library with data modes"):
        library(without_modes)


def test_audio_lengths() -> None:
    assert seconds(silence(12_000)) == 1.5
