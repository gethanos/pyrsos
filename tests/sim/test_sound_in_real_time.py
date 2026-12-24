# SPDX-License-Identifier: AGPL-3.0-or-later
"""The modem on sound devices, in real time, through a sound server of the test's own
(T7.8; decision 0119). A real card is T7.10's."""

import asyncio
from collections.abc import Awaitable, Callable, Iterator

import pytest

pytest.importorskip("numpy")

from pyrsos.adapters.datac import profile
from pyrsos.adapters.datac.adapter import DatacAdapter
from pyrsos.gateway.clock import SystemClock
from pyrsos.gateway.sound.alsa import AlsaError, Pcm
from pyrsos.gateway.sound.device import SoundDevice
from pyrsos.link_api import (
    AdapterEvent,
    ErrorCategory,
    Health,
    HealthEvent,
    JobEvent,
    JobState,
    RxFrame,
    TxJob,
)
from tests.codec2 import needs_codec2
from tests.sound_server import SoundServer, needs_sound

pytestmark = [needs_codec2, needs_sound]


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[SoundServer]:
    server = SoundServer(monkeypatch)
    yield server
    server.close()


class Modem:
    def __init__(self, name: str) -> None:
        clock = SystemClock()
        self.lost: list[str] = []
        out, into = Pcm(f"{name}_out", "playback"), Pcm(f"{name}_in", "capture")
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

    def frames(self) -> list[bytes]:
        return [e.data for e in self.events if isinstance(e, RxFrame)]

    def health(self) -> HealthEvent:
        return [e for e in self.events if isinstance(e, HealthEvent)][-1]


async def until(condition: Callable[[], object], seconds: float = 10) -> None:
    async with asyncio.timeout(seconds):
        while not condition():
            await asyncio.sleep(0.01)


def with_two(test: Callable[[Modem, Modem], Awaitable[None]]) -> None:
    async def go() -> None:
        a, b = await Modem("a").open(), await Modem("b").open()
        try:
            await until(lambda: any(isinstance(e, HealthEvent) for e in a.events))
            await until(lambda: any(isinstance(e, HealthEvent) for e in b.events))
            await test(a, b)
        finally:
            await a.device.close()
            await b.device.close()

    asyncio.run(go())


def test_frames_cross_both_ways_and_their_times_are_right(server: SoundServer) -> None:
    async def test(a: Modem, b: Modem) -> None:
        for sender, receiver, frame in ((a, b, b"from a" * 9), (b, a, b"from b" * 9)):
            sender.events.clear()
            await sender.adapter.submit(TxJob((frame,), robust=True, pollable_last=False))
            await until(lambda sender=sender: JobState.COMPLETED in sender.jobs())
            await until(lambda receiver=receiver: receiver.frames())
            assert receiver.frames() == [frame]
            jobs = sender.jobs()
            burst = profile.MODES[profile.ROBUST_MODE].burst_ms
            assert abs(jobs[JobState.TX_COMPLETED] - jobs[JobState.TX_STARTED] - burst) <= 20
            (rx,) = [e for e in receiver.events if isinstance(e, RxFrame)]
            # Within what both ends declare (spec 3.6).
            bound = receiver.adapter.capabilities.timing.rx_uncertainty_ms
            assert -40 <= rx.at_ms - jobs[JobState.TX_COMPLETED] <= bound + 40
        assert not a.lost and not b.lost

    with_two(test)


@pytest.mark.parametrize("what", ["disappears", "freezes"])
def test_a_card_lost_during_a_burst_fails_it(server: SoundServer, what: str) -> None:
    async def test(a: Modem, b: Modem) -> None:
        await a.adapter.submit(TxJob((b"x" * 50,), robust=True, pollable_last=False))
        await until(lambda: JobState.TX_STARTED in a.jobs())
        await asyncio.sleep(0.5)
        loop = asyncio.get_running_loop()
        at = loop.time()
        server.kill() if what == "disappears" else server.freeze()
        await until(lambda: JobState.FAILED in a.jobs())
        assert loop.time() - at < 0.6
        assert JobState.TX_COMPLETED not in a.jobs() and len(a.lost) == 1
        assert a.health().health is Health.FAILED
        assert a.health().error is ErrorCategory.DEVICE
        await until(lambda: b.lost)  # it hears nothing any more
        if what == "freezes":
            server.kill()  # the threads come back from the driver

    with_two(test)


def test_a_device_that_is_not_there_says_so(server: SoundServer) -> None:
    server.kill()
    with pytest.raises(AlsaError, match="cannot open a_out for playback"):
        Pcm("a_out", "playback")
    with pytest.raises(AlsaError):
        Pcm("no such device", "capture")
