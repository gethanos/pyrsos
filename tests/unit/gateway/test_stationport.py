# SPDX-License-Identifier: AGPL-3.0-or-later
"""The station's port on a radio that takes time (decision 0119): what the runtime is
told, and when the modem gets its job."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import cast

import pytest

from pyrsos.adapters.fake import FakeAdapter
from pyrsos.gateway.stationport import StationPort
from pyrsos.link_api import (
    AdapterEvent,
    ErrorCategory,
    Health,
    HealthEvent,
    JobEvent,
    JobState,
    QueueFull,
    RxFrame,
    TxJob,
)
from pyrsos.transport.runtime import StationRuntime
from tests.unit.gateway.test_before_keying import DialRadio, busy
from tests.unit.gateway.test_txcontrol import REQ, loop_controller


class Port(StationPort):
    def passband_hz(self, job: TxJob) -> tuple[int, int]:
        return 300, 2_800

    def reserved_ms(self, job: TxJob) -> int:
        return 400


@dataclass
class Told:
    """What the port tells the runtime."""

    not_keyed_for: list[str] = field(default_factory=list)
    ends: list[bool] = field(default_factory=list)

    def not_keyed(self, reason: str, retry_at: int | None = None) -> None:
        self.not_keyed_for.append(reason)

    def transmitted(self, ok: bool, air_ms: int = 0) -> None:
        self.ends.append(ok)

    def channel_unknown(self) -> None: ...


class Modem(FakeAdapter):
    """Hands its events over at once, and plays until the test ends the job."""

    listener = None
    refuses = False

    def _emit(self, event: AdapterEvent) -> None:
        if self.listener is not None:
            self.listener(event)

    async def submit(self, job: TxJob) -> int:
        if self.refuses:
            raise QueueFull
        return await super().submit(job)


class Rig:
    def __init__(self) -> None:
        self.radio = DialRadio()
        self.controller = loop_controller(self.radio)
        self.modem = Modem(self.controller.clock)
        self.told = Told()
        self.port = Port(
            self.modem,
            self.controller,
            cast(StationRuntime, self.told),
            channel_profile=1,
            dial_hz=REQ.dial_hz,
        )

    def transmit(self) -> tuple[str, int | None] | None:
        return self.port.transmit((b"a frame",), True)

    async def settle(self) -> None:
        async with asyncio.timeout(3):
            await asyncio.sleep(0.02)
            while not self.controller.idle:
                await asyncio.sleep(0.01)


def on(test: Callable[[Rig], Awaitable[None]]) -> None:
    async def go() -> None:
        await test(Rig())

    asyncio.run(go())


def test_a_burst_taken_and_not_keyed_goes_back_to_the_runtime() -> None:
    async def test(rig: Rig) -> None:
        assert rig.transmit() is None  # taken: the radio is being asked
        await asyncio.sleep(0.02)
        assert not rig.told.not_keyed_for
        busy(rig.controller)
        rig.radio.dial_gate.set()
        await rig.settle()
        assert rig.told == Told(["channel_busy"]) and not rig.modem.jobs

    on(test)


def test_a_refusal_known_at_once_is_the_answer() -> None:
    async def test(rig: Rig) -> None:
        busy(rig.controller)
        assert rig.transmit() == ("channel_busy", None)
        await rig.settle()
        assert rig.told == Told()

    on(test)


def test_a_burst_for_a_dial_that_moved_goes_back_and_nothing_inhibits() -> None:
    async def test(rig: Rig) -> None:
        rig.radio.dial_gate.set()
        rig.radio.reads_hz = REQ.dial_hz + 500
        rig.controller.on_dial = lambda hz: setattr(rig.port, "paused", True)
        assert rig.transmit() is None
        await rig.settle()
        assert rig.told == Told(["dial_moved"])
        assert rig.transmit() == ("paused", None)  # at once from then on
        assert rig.controller.inhibited is None and not rig.radio.keyed_count

    on(test)


def test_what_is_heard_while_paused_is_not_the_stations() -> None:
    async def test(rig: Rig) -> None:
        heard: list[bytes] = []
        rig.told.receive = lambda data, *_: heard.append(data)  # type: ignore[attr-defined]
        for paused in (True, False):
            rig.port.paused = paused
            rig.port.on_event(RxFrame(b"a frame", 0, 0, None))
        assert heard == [b"a frame"]

    on(test)


def test_a_late_key_plays_nothing_and_the_burst_goes_back() -> None:
    async def test(rig: Rig) -> None:
        rig.radio.dial_gate.set()
        rig.radio.key_gate.clear()
        assert rig.transmit() is None
        await asyncio.sleep(0.5)  # the watchdog has ended the grant
        rig.radio.key_gate.set()
        await rig.settle()
        assert rig.told == Told(["key_timeout"]) and not rig.modem.jobs
        assert not rig.radio.keyed and rig.controller.inhibited == "ptt_unverified"

    on(test)


def test_the_radio_is_unkeyed_before_the_runtime_hears_and_not_yet_read_back() -> None:
    async def test(rig: Rig) -> None:
        rig.radio.dial_gate.set()
        rig.radio.readback_gate.clear()
        assert rig.transmit() is None
        await asyncio.sleep(0.05)
        assert rig.radio.keyed and len(rig.modem.jobs) == 1
        keyed_then: list[bool] = []
        rig.told.transmitted = lambda ok, air_ms=0: keyed_then.append(rig.radio.keyed)  # type: ignore[method-assign]
        rig.modem.finish(1)
        await asyncio.sleep(0.05)
        assert keyed_then == [False] and not rig.controller.idle
        rig.radio.readback_gate.set()
        await rig.settle()

    on(test)


@pytest.mark.parametrize(
    "ends", ["watchdog", "stop", "radio lost", "card lost", "sound run dry", "shutdown"]
)
def test_a_burst_that_was_heard_in_part_is_never_told_as_not_keyed(ends: str) -> None:
    # Going back to the queue with its number would send the same number twice
    # (decision 0122): once there was sound it is a burst that failed.
    async def test(rig: Rig) -> None:
        rig.radio.dial_gate.set()
        assert rig.transmit() is None
        await asyncio.sleep(0.05)
        assert rig.radio.keyed and len(rig.modem.jobs) == 1
        if ends == "watchdog":
            await asyncio.sleep(0.5)
        elif ends == "stop":
            await rig.controller.emergency_stop()
        elif ends == "radio lost":
            rig.controller.radio_fault()
        elif ends == "shutdown":
            rig.controller.shut_down()
        else:  # the modem's own word: the job is over
            rig.port.on_event(JobEvent(1, JobState.FAILED, 0, ErrorCategory.DEVICE))
            if ends == "card lost":
                rig.port.on_event(HealthEvent(Health.FAILED, ErrorCategory.DEVICE))
        assert not rig.radio.keyed  # in the same step
        if ends not in ("card lost", "sound run dry"):
            assert rig.modem.jobs[1].done
        await rig.settle()
        assert rig.told == Told([], [False])

    on(test)


def test_a_job_that_fails_by_itself_ends_by_the_same_rule() -> None:
    async def test(rig: Rig) -> None:
        rig.radio.dial_gate.set()
        rig.radio.unkey_gate.clear()  # the normal command hangs: the direct release does not
        assert rig.transmit() is None
        await asyncio.sleep(0.05)
        assert rig.radio.keyed
        rig.modem.script = lambda *_: ()
        rig.port.on_event(JobEvent(1, JobState.FAILED, 0, ErrorCategory.DEVICE))
        assert not rig.radio.keyed  # in the same step
        rig.radio.unkey_gate.set()
        await rig.settle()
        assert rig.told == Told([], [False])
        assert any(what == "cut job failed" for _, what in rig.controller.log)

    on(test)


def test_a_modem_that_refuses_a_keyed_burst_counts_as_a_failure() -> None:
    # Going back to the queue would key the radio for it again and again.
    async def test(rig: Rig) -> None:
        rig.radio.dial_gate.set()
        rig.modem.refuses = True
        assert rig.transmit() is None
        await rig.settle()
        assert rig.told == Told([], [False]) and not rig.radio.keyed

    on(test)
