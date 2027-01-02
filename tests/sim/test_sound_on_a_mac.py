# SPDX-License-Identifier: AGPL-3.0-or-later
"""The sound on a Mac with CoreAudio itself, in real time (decision 0183), on a virtual sound
card that plays back what it is given: BlackHole 2ch. Nothing here is a real card.

The tests skip where it is not installed, except where PYRSOS_REQUIRE_MAC_SOUND is set, as
in CI."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("numpy")

from pyrsos.adapters.datac import profile
from pyrsos.adapters.datac.adapter import DatacAdapter
from pyrsos.gateway import station_setup
from pyrsos.gateway.clock import SystemClock
from pyrsos.gateway.sound import coreaudio
from pyrsos.gateway.sound.coreaudio import MacStream
from pyrsos.gateway.sound.device import SoundDevice
from pyrsos.gateway.sound.mac_volume import MacMixer
from pyrsos.link_api import AdapterEvent, HealthEvent, JobEvent, JobState, RxFrame, TxJob
from tests.codec2 import needs_codec2
from tests.hamlib import needs_hamlib
from tests.sim.test_gateways_on_sound_cards import exchange_messages
from tests.sim.test_sound_in_real_time import until

SETTLED_S = 1.0  # after a broken burst, which may still be received
TRIES = 6  # of a burst, on a computer that others use too
REQUIRED = os.environ.get("PYRSOS_REQUIRE_MAC_SOUND") == "1"


def loopback() -> str | None:
    if sys.platform != "darwin":
        return None
    found = [d.uid for d in coreaudio.system().devices() if d.name.startswith("BlackHole")]
    return found[0] if found else None


CARD = loopback()
pytestmark = [
    needs_codec2,
    pytest.mark.skipif(CARD is None and not REQUIRED, reason="no virtual sound card on a Mac"),
]


@pytest.fixture
def card() -> str:
    assert CARD is not None, "BlackHole is not among CoreAudio's devices"
    return CARD


class Modem:
    """One of two on the same card: each hears the other, and not itself while it sends."""

    def __init__(self, card: str) -> None:
        clock = SystemClock()
        self.lost: list[str] = []
        out, into = MacStream(card, "playback"), MacStream(card, "capture")
        self.device = SoundDevice(clock, out, into, self.lost.append)
        loop = asyncio.get_running_loop()
        self.adapter = DatacAdapter(clock, self.device, lambda call: loop.call_soon(call))
        self.device.listener = self.adapter
        self.events: list[AdapterEvent] = []
        self.adapter.listener = self.events.append

    async def open(self) -> "Modem":
        await self.adapter.open(profile.PROFILE)
        self.device.open()
        return self

    def jobs(self) -> dict[JobState, int]:
        return {e.state: e.at_ms for e in self.events if isinstance(e, JobEvent)}

    def received(self) -> list[RxFrame]:
        return [e for e in self.events if isinstance(e, RxFrame)]


async def exchange(sender: Modem, receiver: Modem, frame: bytes) -> bool:
    """One burst from one to the other, whole and with the right times. False: the computer was
    held up meanwhile, and the sound said so; then the burst may be broken, and is sent again."""

    def notes() -> list[str]:
        return [*sender.device.notes, *receiver.device.notes]

    before = notes()
    sender.events.clear()
    receiver.events.clear()
    await sender.adapter.submit(TxJob((frame,), robust=True, pollable_last=False))
    await until(lambda: {JobState.COMPLETED, JobState.FAILED} & sender.jobs().keys())
    await until(lambda: receiver.received() or notes() != before)
    if notes() != before:
        print(f"held up: {notes()[len(before) :]}")
        await asyncio.sleep(SETTLED_S)
        return False
    (rx,) = receiver.received()
    jobs, burst = sender.jobs(), profile.MODES[profile.ROBUST_MODE].burst_ms
    sent = jobs[JobState.TX_COMPLETED] - jobs[JobState.TX_STARTED]
    late = rx.at_ms - jobs[JobState.TX_COMPLETED]
    print(f"sent for {sent} ms, its burst is {burst} ms; heard {late} ms after")
    assert rx.data == frame and abs(sent - burst) <= 20
    assert -40 <= late <= receiver.adapter.capabilities.timing.rx_uncertainty_ms + 40
    return True


def test_frames_cross_both_ways_and_their_times_are_right(card: str) -> None:
    async def go() -> None:
        a, b = await Modem(card).open(), await Modem(card).open()
        try:
            for modem in (a, b):
                await until(lambda m=modem: any(isinstance(e, HealthEvent) for e in m.events))
            for sender, receiver, frame in ((a, b, b"from a" * 9), (b, a, b"from b" * 9)):
                for _ in range(TRIES):
                    if await exchange(sender, receiver, frame):
                        break
                else:
                    pytest.fail(f"the computer was held up in each of {TRIES} bursts")
            assert not a.lost and not b.lost
        finally:
            await a.device.close()
            await b.device.close()

    asyncio.run(go())


def test_no_other_program_gets_the_card_until_it_is_closed(card: str) -> None:
    other = (
        "import sys; from pyrsos.gateway.sound.coreaudio import *\n"
        "from pyrsos.gateway.radio.mac import card_held_by\n"
        "try: MacStream(sys.argv[1], 'playback').close()\n"
        "except CoreAudioError as e: print(e.held, card_held_by(sys.argv[1]))\n"
        "else: print('opened')"
    )

    def asked() -> str:
        command = [sys.executable, "-c", other, card]
        return subprocess.run(command, capture_output=True, text=True, check=True).stdout.strip()

    ours = MacStream(card, "playback")
    try:
        said = asked()
    finally:
        ours.close()
    assert said.startswith("True ") and f"(PID {os.getpid()})" in said
    assert asked() == "opened"


def test_the_volume_is_set_and_read_back(card: str) -> None:
    mixer = MacMixer(card, card)
    before = mixer.transmit()
    assert before is not None
    try:
        for percent in (30, 80):
            assert mixer.set_transmit(percent)
            assert abs((mixer.transmit() or 0) - percent) <= 2
    finally:
        mixer.set_transmit(before)


@needs_hamlib
@pytest.mark.timeout(300)
def test_two_gateways_exchange_messages_on_a_mac(
    card: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whole gateways, with Hamlib's rigctld and emulated radios on pseudo-terminals."""
    monkeypatch.setattr(station_setup, "UNTESTED", False)  # its question has tests of its own
    mixer = MacMixer(card, card)
    before = mixer.transmit(), mixer.receive()
    try:
        exchange_messages(tmp_path, lambda name, end: f"coreaudio:{card}")
    finally:
        for put_back, percent in zip((mixer.set_transmit, mixer.set_receive), before, strict=True):
            if percent is not None:  # the card has such a volume
                put_back(percent)
