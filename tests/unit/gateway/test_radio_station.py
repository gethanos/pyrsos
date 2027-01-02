# SPDX-License-Identifier: AGPL-3.0-or-later
"""The station's radio side and its connection manager (T5.8; decision 0089),
with Hamlib's real rigctld against an emulated Kenwood TS-480 through the
gateway's own port. A symbolic link stands for the radio's /dev/serial/by-id
name, so a test can take one emulated radio away and put another at the same
name, as a USB cable unplugged and plugged in again. A health read is the
frequency (``FA`` on this radio), a PTT read is ``IF``: the emulator's log
tells them apart."""

import asyncio
import logging
import os
import sys
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from pyrsos.gateway.clock import SystemClock
from pyrsos.gateway.logs import FaultLog
from pyrsos.gateway.radio.hamlib import SerialCaps
from pyrsos.gateway.radio.rigctld import RadioSettings, RigctldError
from pyrsos.gateway.radio.station import FAULT, TUNE_CARRIER, StationRadio, data_modes
from pyrsos.gateway.txcontrol import DutyCycle, TxDenied, TxPolicy, TxRequest
from tests.hamlib import needs_hamlib
from tests.radio_emulator import TS480, KenwoodRadio, RecordedLines

pytestmark = [
    pytest.mark.skipif(sys.platform == "win32", reason="Windows has a port of its own"),
    needs_hamlib,
]

POLICY = TxPolicy(frozenset({1}), {1: ((14_000_000, 14_350_000),)}, DutyCycle(30_000, 1.0), 0)
QUICK = {"settle_s": 0.1, "confirm_s": 0.1, "poll_s": 0.05}  # line PTT: no CAT cache to wait out


def request(airtime_ms: int) -> TxRequest:
    return TxRequest(1, 14_074_000, (300, 2800), airtime_ms)


def run(coro: Callable[[], Any]) -> Any:
    return asyncio.run(coro())


async def until(check: Callable[[], bool], timeout_s: float = 10.0) -> None:
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout_s
    while not check():
        if loop.time() > end:
            raise AssertionError("timed out")
        await asyncio.sleep(0.02)


class Station:
    """A station radio on a by-id link to an emulated radio, with its fault log."""

    def __init__(self, tmp: Path, ptt: str = "rts", **kwargs: Any) -> None:
        self.link = tmp / "usb-1a86_USB_Serial-if00-port0"
        self.events: list[tuple[str, float | None]] = []
        self.reopens_at_fault: list[int] = []
        self.faults = FaultLog(logging.getLogger("test"), SystemClock().monotonic_ms)
        self.faults.listeners.append(lambda kind, detail, s: self.events.append((kind, s)))
        settings = RadioSettings(TS480, str(self.link), ptt, 38400)
        timing = {**QUICK, **kwargs.pop("timing", {})}
        policy = kwargs.pop("policy", POLICY)
        self.radio = StationRadio(
            settings, SystemClock(), policy, self.faults, lines=RecordedLines(), **kwargs, **timing
        )
        self.told: list[tuple[str, dict[str, Any]]] = []
        self.radio.on_tune = lambda what, data: self.told.append((what, data))

    def plug(self, emulated: KenwoodRadio) -> None:
        if self.link.is_symlink():
            self.link.unlink()
        os.symlink(emulated.path, self.link)


def test_open_checks_that_the_radio_answers_and_makes_one_controller(tmp_path: Path) -> None:
    async def go(emulated: KenwoodRadio) -> None:
        s = Station(tmp_path)
        s.plug(emulated)
        ptt = await s.radio.open()
        try:
            assert ptt.healthy and s.radio.controller is not None
            assert s.radio.controller.idle and s.radio.controller.inhibited is None
            assert "FA" in emulated.heard  # the health read: the frequency
            # Without a modem the controller waits for no adapter (decision 0089).
            assert s.radio.controller.adapter_down is None
            assert not s.radio.controller.channel_sensing
        finally:
            await s.radio.close()
        assert not ptt.healthy

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_devices_that_change_while_they_are_looked_at_end_nothing(tmp_path: Path) -> None:
    # The rule on RTS looks at them before each opening (decision 0180).
    looks: list[int] = []

    def refused() -> str | None:
        looks.append(1)
        if len(looks) == 2:
            raise FileNotFoundError("gone meanwhile")
        return "not this one" if len(looks) == 3 else None

    async def go(emulated: KenwoodRadio) -> None:
        s = Station(tmp_path, refused=refused, first_pause_s=0.02, interval_s=0.05)
        s.plug(emulated)
        await s.radio.open()
        manager = asyncio.create_task(s.radio.run())
        controller = s.radio.controller
        assert controller is not None
        try:
            s.radio._port_lost("the cable was pulled")
            await until(lambda: len(looks) == 4 and controller.inhibited is None)
        finally:
            manager.cancel()
            with pytest.raises(asyncio.CancelledError):
                await manager

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_health_reads_never_run_during_a_grant_or_its_readback(tmp_path: Path) -> None:
    async def go(emulated: KenwoodRadio) -> None:
        s = Station(tmp_path, interval_s=0.05, timing={"settle_s": 0.4, "confirm_s": 0.2})
        s.plug(emulated)
        await s.radio.open()
        manager = asyncio.create_task(s.radio.run())
        controller = s.radio.controller
        assert controller is not None
        try:
            await asyncio.sleep(0.3)  # health reads while idle
            assert emulated.heard.count("FA") >= 3
            grant = await controller.request(request(800))
            async with grant:
                start = len(emulated.heard)  # its own look at the dial is before it keys
                await asyncio.sleep(0.6)
            await until(lambda: controller.idle)  # the readback is done
            during = emulated.heard[start:]
            assert "FA" not in during  # no health read while keyed or reading back
            assert "IF" in during  # the readback asked the radio
            await asyncio.sleep(0.3)
            assert "FA" in emulated.heard[start + len(during) :]  # and they resume
        finally:
            manager.cancel()
            with pytest.raises(asyncio.CancelledError):
                await manager

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_a_lost_port_while_keyed_drops_at_once_and_recovers_only_after_readback(
    tmp_path: Path,
) -> None:
    # The radio's USB goes while it transmits: PTT dropped and transmission
    # inhibited when the relay sees the loss, not at the next health read. The
    # radio is opened again by its by-id name when it comes back, under a new
    # device, and transmission comes back only once PTT reads back released.
    async def go() -> None:
        s = Station(tmp_path, interval_s=5.0, first_pause_s=0.05, max_pause_s=0.2)
        s.faults.listeners.append(
            lambda kind, detail, sec: sec is None and s.reopens_at_fault.append(s.radio.reopens)
        )
        first = KenwoodRadio().__enter__()
        second = KenwoodRadio()  # made now, so it gets another device, as a replug does
        assert second.path != first.path
        s.plug(first)
        await s.radio.open()
        manager = asyncio.create_task(s.radio.run())
        controller = s.radio.controller
        assert controller is not None and s.radio.ptt is not None
        try:
            grant = await controller.request(request(20_000))
            await grant.__aenter__()
            assert grant.keyed
            first.__exit__(None, None, None)  # unplugged
            s.link.unlink()
            await until(lambda: controller.inhibited is not None, 3.0)  # long before 5 s
            assert controller.inhibited == "radio_fault" and not grant.keyed
            # Reported by the relay itself, before any attempt to open the radio again.
            assert s.reopens_at_fault == [0]
            assert not s.radio.ptt.healthy and (FAULT, None) in s.events
            with pytest.raises(TxDenied):
                await controller.request(request(500))
            await grant.__aexit__(None, None, None)
            await asyncio.sleep(0.5)  # gone: not there, after growing pauses
            assert controller.inhibited == "radio_absent"
            with second:  # plugged in again, under another device
                s.plug(second)
                await until(lambda: controller.inhibited is None)
                assert s.radio.ptt.healthy
                assert [kind for kind, sec in s.events] == [FAULT, FAULT]
                assert s.events[1][1] is not None  # the fault cleared
                recovered = [t for t, what in controller.log if what == "recovered"]
                assert recovered  # through the controller's readback, not the reopening
                async with await controller.request(request(300)):
                    pass
                await until(lambda: controller.idle)
                assert controller.inhibited is None
        finally:
            manager.cancel()
            with pytest.raises(asyncio.CancelledError):
                await manager

    run(go)


def test_a_radio_that_stops_answering_is_unhealthy_then_reopened(tmp_path: Path) -> None:
    async def go(emulated: KenwoodRadio) -> None:
        s = Station(tmp_path, interval_s=0.1, first_pause_s=0.05)
        s.plug(emulated)
        await s.radio.open()
        manager = asyncio.create_task(s.radio.run())
        controller = s.radio.controller
        assert controller is not None and s.radio.owned is not None
        try:
            process = s.radio.owned.process
            assert process is not None and process._process is not None
            process._process.kill()  # rigctld dies: the next health read fails
            await until(lambda: controller.inhibited == "radio_fault")
            await until(lambda: s.radio.reopens >= 1 and controller.inhibited is None)
            assert s.radio.ptt is not None and s.radio.ptt.healthy
        finally:
            manager.cancel()
            with pytest.raises(asyncio.CancelledError):
                await manager

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_an_emergency_stop_is_not_lifted_by_the_connection_manager(tmp_path: Path) -> None:
    async def go(emulated: KenwoodRadio) -> None:
        s = Station(tmp_path, interval_s=0.05)
        s.plug(emulated)
        await s.radio.open()
        manager = asyncio.create_task(s.radio.run())
        controller = s.radio.controller
        assert controller is not None
        try:
            await controller.emergency_stop()
            await asyncio.sleep(0.6)  # many healthy reads
            assert controller.inhibited == "emergency_stop"
            assert "recovered" not in [what for _, what in controller.log]
        finally:
            manager.cancel()
            with pytest.raises(asyncio.CancelledError):
                await manager

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_the_log_says_the_radio_is_back_while_a_stop_is_held(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # Decision 0096: the radio's fault stays until PTT is verified, which a held
    # stop leaves to the operator's recovery; the log says once that the radio
    # answers again, so the operator knows to recover.
    async def go(emulated: KenwoodRadio) -> None:
        s = Station(tmp_path, interval_s=0.05, first_pause_s=0.05)
        s.plug(emulated)
        await s.radio.open()
        manager = asyncio.create_task(s.radio.run())
        controller = s.radio.controller
        assert controller is not None and s.radio.owned is not None
        try:
            await controller.emergency_stop()
            process = s.radio.owned.process
            assert process is not None and process._process is not None
            process._process.kill()  # rigctld dies: a radio fault, then a reopening
            await until(lambda: "the radio answers again" in caplog.text)
            await asyncio.sleep(0.3)  # more healthy reads: said once
            assert caplog.text.count("the radio answers again") == 1
            assert "inhibited (emergency_stop) until an operator recovers it" in caplog.text
            assert s.events == [(FAULT, None)] and controller.inhibited == "emergency_stop"
            assert await controller.recover() == "ok"
            await until(lambda: len(s.events) == 2)  # verified: the fault clears
        finally:
            manager.cancel()
            with pytest.raises(asyncio.CancelledError):
                await manager

    caplog.set_level(logging.INFO, logger="test")
    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_an_unverified_ptt_is_lifted_after_its_readback_but_a_stuck_one_is_not(
    tmp_path: Path,
) -> None:
    # A PTT that could not be read is verified by the readback once the radio
    # answers; one read back keyed is a hardware fault for the operator.
    async def go(emulated: KenwoodRadio) -> None:
        s = Station(tmp_path, interval_s=0.05)
        s.plug(emulated)
        await s.radio.open()
        manager = asyncio.create_task(s.radio.run())
        controller = s.radio.controller
        assert controller is not None
        try:
            controller.inhibit("ptt_unverified")
            await until(lambda: controller.inhibited is None)
            controller.inhibit("ptt_stuck")
            await asyncio.sleep(0.6)  # many healthy reads
            assert controller.inhibited == "ptt_stuck"
        finally:
            manager.cancel()
            with pytest.raises(asyncio.CancelledError):
                await manager

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_a_radio_that_answers_again_with_ptt_keyed_needs_the_operator(tmp_path: Path) -> None:
    # After a radio fault the radio answers again, but its PTT reads back keyed:
    # a stuck PTT, which the connection manager never lifts, even once PTT later
    # reads released.
    async def go(emulated: KenwoodRadio) -> None:
        s = Station(tmp_path, interval_s=0.05, first_pause_s=0.05)
        s.plug(emulated)
        await s.radio.open()
        manager = asyncio.create_task(s.radio.run())
        controller = s.radio.controller
        assert controller is not None and s.radio.owned is not None
        try:
            process = s.radio.owned.process
            assert process is not None and process._process is not None
            emulated.transmitting = True  # the radio transmits, whatever keyed it
            process._process.kill()  # rigctld dies: a radio fault, then a reopening
            await until(lambda: controller.inhibited == "ptt_stuck")
            assert s.radio.reopens >= 1
            assert s.events == [(FAULT, None)]  # never reported recovered
            emulated.transmitting = False
            await asyncio.sleep(0.6)  # many healthy reads, PTT now released
            assert controller.inhibited == "ptt_stuck"
            assert "recovered" not in [what for _, what in controller.log]
            assert s.events == [(FAULT, None)]
        finally:
            manager.cancel()
            with pytest.raises(asyncio.CancelledError):
                await manager

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_the_radio_fault_clears_only_once_ptt_reads_back_released(tmp_path: Path) -> None:
    # The radio answers again at once, but the readback takes its settling time:
    # until it says released, the fault stays reported and transmission inhibited.
    async def go(emulated: KenwoodRadio) -> None:
        s = Station(tmp_path, interval_s=0.05, first_pause_s=0.05, timing={"settle_s": 1.0})
        s.plug(emulated)
        await s.radio.open()
        manager = asyncio.create_task(s.radio.run())
        controller = s.radio.controller
        assert controller is not None and s.radio.owned is not None
        try:
            process = s.radio.owned.process
            assert process is not None and process._process is not None
            process._process.kill()
            await until(
                lambda: s.radio.reopens >= 1 and s.radio.ptt is not None and s.radio.ptt.healthy
            )
            assert controller.inhibited == "radio_fault"  # the readback still settling
            assert s.events == [(FAULT, None)]
            await until(lambda: controller.inhibited is None)
            assert [kind for kind, _ in s.events] == [FAULT, FAULT] and s.events[1][1] is not None
        finally:
            manager.cancel()
            with pytest.raises(asyncio.CancelledError):
                await manager

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


# A built-in tuner, with a 4 s key-down limit. A tune is read back
# with the readback's own timing: Hamlib's Kenwood backend answers PTT from a
# cache for a moment after the tune starts (decision 0088).
TUNING = TxPolicy(frozenset({TUNE_CARRIER}), {TUNE_CARRIER: None}, DutyCycle(4_000, 1.0))
READBACK = {"settle_s": 1.0, "confirm_s": 0.5, "poll_s": 0.25}


def test_a_tune_runs_under_a_grant_and_the_radio_ends_it(tmp_path: Path) -> None:
    # Spec 13.2, 13.3; decision 0090: the operator's tune starts the radio's
    # tuner on whatever frequency was named, a band edge or a band of one country
    # included (decision 0119). The radio ends its tune on its own; PTT read back
    # released completes it.
    async def go(emulated: KenwoodRadio) -> None:
        s = Station(tmp_path, policy=TUNING, timing=READBACK)
        s.plug(emulated)
        await s.radio.open()
        try:
            emulated.tune_s = 1.5
            assert await (await s.radio.tune(5_351_500))
            assert emulated.tunes == 1 and emulated.frequency == "00005351500"
            assert [what for what, _ in s.told] == ["radio.tune_started", "radio.tune_completed"]
            assert s.told[1][1]["frequency_hz"] == 5_351_500 and s.told[1][1]["seconds"] > 1
            assert s.radio.controller is not None and s.radio.controller.inhibited is None
        finally:
            await s.radio.close()

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_a_tune_that_fails_says_what_the_radio_said(tmp_path: Path) -> None:
    # The reason alone, radio_unhealthy, says nothing of which command failed; the
    # event carries rigctld's own words (decision 0090).
    from pyrsos.gateway.radio.rigctld import RigctldError

    async def go(emulated: KenwoodRadio) -> None:
        s = Station(tmp_path, policy=TUNING)
        s.plug(emulated)
        await s.radio.open()
        assert s.radio.ptt is not None

        async def refused(dial_hz: int) -> None:
            raise RigctldError("the radio reads 14270000 Hz, not 14200000 Hz: no tune")

        s.radio.ptt.dial = refused  # type: ignore[method-assign]
        try:
            assert not await (await s.radio.tune(14_200_000))
            assert s.told[-1] == (
                "radio.tune_failed",
                {
                    "frequency_hz": 14_200_000,
                    "reason": "radio_unhealthy",
                    "detail": "the radio reads 14270000 Hz, not 14200000 Hz: no tune",
                },
            )
            assert emulated.tunes == 0
        finally:
            await s.radio.close()

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_a_frequency_refused_then_taken_is_reported_with_the_tune(tmp_path: Path) -> None:
    # A radio that refused the frequency it took, as the G90 does: the tune goes
    # ahead on the dial read back, and its completion says what the radio answered.
    async def go(emulated: KenwoodRadio) -> None:
        s = Station(tmp_path, policy=TUNING, timing=READBACK)
        s.plug(emulated)
        await s.radio.open()
        ptt = s.radio.ptt
        assert ptt is not None
        dial = ptt.dial
        note = (
            "rigctld set_freq was refused (Hamlib error -9); the radio reads 14200000 Hz, as asked"
        )

        async def refused_then_taken(dial_hz: int) -> None:
            await dial(dial_hz)
            ptt.tune_note = note

        ptt.dial = refused_then_taken  # type: ignore[method-assign]
        emulated.tune_s = 1.5
        try:
            assert await (await s.radio.tune(14_200_000))
            what, data = s.told[-1]
            assert what == "radio.tune_completed" and data["detail"] == note
        finally:
            await s.radio.close()

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_a_radio_without_the_tuner_allowed_is_never_tuned(tmp_path: Path) -> None:
    async def go(emulated: KenwoodRadio) -> None:
        s = Station(tmp_path)  # the policy allows no tune
        s.plug(emulated)
        await s.radio.open()
        try:
            with pytest.raises(TxDenied) as refused:
                await s.radio.tune(14_200_000)
            assert refused.value.reason == "not_authorized" and emulated.tunes == 0
        finally:
            await s.radio.close()

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_a_tune_past_the_key_down_limit_is_lifted_once_the_radio_ends_it(tmp_path: Path) -> None:
    # Decision 0090: past the limit the tune fails and transmission is inhibited;
    # nothing unkeys the radio, which may go on tuning. The connection manager
    # lifts the inhibit once PTT reads back released, with no radio fault reported.
    async def go(emulated: KenwoodRadio) -> None:
        s = Station(tmp_path, policy=TUNING, timing=READBACK, interval_s=0.1)
        s.plug(emulated)
        await s.radio.open()
        manager = asyncio.create_task(s.radio.run())
        controller = s.radio.controller
        assert controller is not None
        try:
            emulated.tune_s = 60.0
            assert not await (await s.radio.tune(14_200_000))
            assert controller.inhibited == "tune_overrun" and emulated.transmitting
            assert s.told[-1] == (
                "radio.tune_failed",
                {"frequency_hz": 14_200_000, "reason": "tune_overrun"},
            )
            await asyncio.sleep(2.0)  # readbacks find the radio still tuning
            assert controller.inhibited == "tune_overrun"
            emulated.transmitting = False  # the radio ends its tune
            await until(lambda: controller.inhibited is None)
            assert s.events == []  # not a radio fault
        finally:
            manager.cancel()
            with pytest.raises(asyncio.CancelledError):
                await manager

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_a_turned_dial_pauses_and_the_operator_chooses_any_frequency(tmp_path: Path) -> None:
    # Decision 0119: the operator owns the radio. A dial elsewhere is a state, not a
    # fault; Pyrsos goes on by itself when it is back, and works elsewhere only when told.
    async def go(emulated: KenwoodRadio) -> None:
        s = Station(tmp_path, policy=TUNING, timing=READBACK, modem=True)
        s.plug(emulated)
        working: list[int | None] = []
        elsewhere: list[int | None] = []
        s.radio.on_working = working.append
        s.radio.on_elsewhere = lambda: elsewhere.append(s.radio.frequency_hz)
        await s.radio.open()
        controller = s.radio.controller
        assert controller is not None
        controller.adapter_ready()
        controller.channel_assessed(False, 0)
        manager = asyncio.create_task(s.radio.run())
        try:
            assert s.radio.paused and not working  # none was ever chosen
            assert await s.radio.use_frequency() == "ok"
            assert not s.radio.paused and working == [14_074_000]
            emulated.frequency = "00005351500"
            await until(lambda: s.radio.paused)
            assert working[-1] is None and s.radio.works_on_hz == 14_074_000
            elsewhere.clear()
            emulated.frequency = "00005352500"  # he turns it further: told once (0134)
            await until(lambda: bool(elsewhere))
            await asyncio.sleep(0.2)
            assert elsewhere == [5_352_500] and working[-1] is None
            emulated.frequency = "00014074000"
            await until(lambda: not s.radio.paused)
            assert working == [14_074_000, None, 14_074_000]
            emulated.frequency = "00007100000"
            await until(lambda: s.radio.paused)
            assert await s.radio.use_frequency() == "ok" and working[-1] == 7_100_000
            assert controller.inhibited is None and not s.events
            await controller.emergency_stop()  # a frequency is chosen while stopped, too
            emulated.frequency = "00005351500"
            await until(lambda: s.radio.paused)
            assert await s.radio.use_frequency() == "ok" and not s.radio.paused
            assert controller.inhibited == "emergency_stop"
            s.radio.ptt.healthy = False  # type: ignore[union-attr]
            assert await s.radio.use_frequency() == "radio_unhealthy"
        finally:
            manager.cancel()
            await asyncio.gather(manager, return_exceptions=True)

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


HERE = 14_074_000
BOTH = TxPolicy(
    frozenset({1, TUNE_CARRIER}),
    {1: ((14_000_000, 14_350_000),), TUNE_CARRIER: None},
    DutyCycle(4_000, 1.0),
    0,
)


@asynccontextmanager
async def working(tmp_path: Path, emulated: KenwoodRadio) -> AsyncIterator[Station]:
    """A station with a modem that heard a quiet channel, on the operator's frequency."""
    s = Station(tmp_path, policy=BOTH, timing=READBACK, modem=True)
    s.plug(emulated)
    await s.radio.open()
    assert s.radio.controller is not None
    s.radio.controller.adapter_ready()
    s.radio.controller.channel_assessed(False, 0)
    s.radio.work_on(HERE)
    try:
        yield s
    finally:
        await s.radio.close()


def test_a_tune_waits_for_the_burst_under_way_and_holds_the_next(tmp_path: Path) -> None:
    # Decision 0130: the burst comes to its own end, the tune goes next, and the
    # station's own traffic after it. The modem is told anew where it works, since
    # what it heard during the carrier says nothing about the channel.
    async def go(emulated: KenwoodRadio) -> None:
        async with working(tmp_path, emulated) as s:
            controller = s.radio.controller
            assert controller is not None
            told: list[int | None] = []
            s.radio.on_working = told.append
            async with await controller.request(request(3_000)) as burst:
                asked = asyncio.create_task(s.radio.tune(HERE))
                await asyncio.sleep(0.5)
                assert burst.keyed and not asked.done() and not emulated.tunes
                with pytest.raises(TxDenied, match="busy"):
                    await s.radio.tune(HERE)  # one at a time
            assert not burst.cut
            tune = await asked
            with pytest.raises(TxDenied, match=r"busy|held"):
                await controller.request(request(500))
            assert not told and await tune
            assert emulated.tunes == 1 and told == [HERE] and not controller.holds
            await controller.request(request(500))

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_a_tune_and_the_choice_of_a_frequency_do_not_overlap(tmp_path: Path) -> None:
    # A band chosen and Tune pressed at once met on the radio: the tune turned the dial back
    # to the band that was left.
    async def go(emulated: KenwoodRadio) -> None:
        async with working(tmp_path, emulated) as s:
            controller = s.radio.controller
            assert controller is not None
            choice = asyncio.create_task(s.radio.use_frequency(AWAY))
            await asyncio.sleep(0)
            assert "mode" in controller.holds  # the radio is being set
            assert await s.radio.use_frequency(HERE) == "radio_busy"  # one choice at a time
            with pytest.raises(TxDenied, match="other_frequency"):
                await s.radio.tune(HERE)  # it waited for the choice, which left HERE
            assert await choice == "ok" and not controller.holds
            assert int(emulated.frequency) == AWAY == s.radio.works_on_hz and not s.radio.paused
            assert not emulated.tunes and controller.inhibited is None
            tune = await s.radio.tune(AWAY)
            assert await s.radio.use_frequency(HERE) == "radio_busy"
            assert await tune and emulated.tunes == 1 and int(emulated.frequency) == AWAY
            controller.channel_assessed(True, controller.clock.monotonic_ms())
            waits = asyncio.create_task(s.radio.tune(AWAY))
            await until(lambda: "tune" in controller.holds)
            assert await s.radio.use_frequency(HERE) == "radio_busy"
            controller.channel_assessed(False, controller.clock.monotonic_ms())
            assert await (await waits) and int(emulated.frequency) == AWAY
            assert await s.radio.use_frequency(HERE) == "ok"

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_a_tune_waits_a_while_for_a_quiet_channel_unless_sent_anyway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def go(emulated: KenwoodRadio) -> None:
        async with working(tmp_path, emulated) as s:
            controller = s.radio.controller
            assert controller is not None
            now = controller.clock.monotonic_ms
            controller.channel_assessed(True, now())
            monkeypatch.setattr("pyrsos.gateway.radio.station.TUNE_WAIT_MS", 300)
            with pytest.raises(TxDenied, match="channel_busy"):
                await s.radio.tune(HERE)
            assert not controller.holds and not emulated.tunes
            assert await (await s.radio.tune(HERE, anyway=True)) and emulated.tunes == 1
            monkeypatch.setattr("pyrsos.gateway.radio.station.TUNE_WAIT_MS", 60_000)
            controller.channel_assessed(True, now())
            asked = asyncio.create_task(s.radio.tune(HERE))
            await asyncio.sleep(0.3)
            assert not asked.done()
            controller.channel_assessed(False, now())
            assert await (await asked) and emulated.tunes == 2

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_a_pause_answers_after_the_transmission_and_a_tune_passes_it(tmp_path: Path) -> None:
    async def go(emulated: KenwoodRadio) -> None:
        async with working(tmp_path, emulated) as s:
            controller = s.radio.controller
            assert controller is not None
            async with await controller.request(request(3_000)) as burst:
                pausing = asyncio.create_task(s.radio.pause())
                await asyncio.sleep(0.3)
                assert burst.keyed and s.radio.paused_by_operator and not pausing.done()
            assert not burst.cut
            await pausing
            assert controller.idle and not s.radio.paused  # the dial is where it was
            with pytest.raises(TxDenied, match="held"):
                await controller.request(request(500))
            assert await (await s.radio.tune(HERE)) and s.radio.paused_by_operator
            with pytest.raises(TxDenied, match="held"):
                await controller.request(request(500))
            s.radio.go_on()
            await controller.request(request(500))

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


@asynccontextmanager
async def for_a_modem(
    tmp_path: Path, emulated: KenwoodRadio, modes: tuple[str, ...]
) -> AsyncIterator[StationRadio]:
    s = Station(tmp_path, policy=BOTH, timing=READBACK, modem=True, data_modes=modes)
    s.plug(emulated)
    await s.radio.open()
    manager = asyncio.create_task(s.radio.run())
    try:
        yield s.radio
    finally:
        manager.cancel()
        await asyncio.gather(manager, return_exceptions=True)


def test_the_choice_of_a_frequency_sets_the_radios_mode_and_reads_it_back(tmp_path: Path) -> None:
    # Decision 0132, with Hamlib's own rigctld. Another mode chosen on the radio pauses
    # the station like another frequency does, and it goes on by itself.
    async def go(emulated: KenwoodRadio) -> None:
        emulated.mode = "1"  # LSB
        async with for_a_modem(tmp_path, emulated, ("USB",)) as radio:
            assert radio.mode == "LSB" and radio.works_in is None and not radio.mode_fits
            assert await radio.use_frequency() == "ok"
            assert emulated.mode == "2" and radio.mode == radio.works_in == "USB"
            assert radio.mode_fits and not radio.paused
            assert radio.controller is not None and not radio.controller.holds
            emulated.mode = "3"  # CW, on the same frequency
            await until(lambda: radio.paused)
            assert radio.other_mode and radio.works_in == "USB"
            emulated.mode = "2"
            await until(lambda: not radio.paused)

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_a_band_sets_the_radios_dial_and_reads_it_back(tmp_path: Path) -> None:
    # Decision 0132, with Hamlib's own rigctld.
    async def go(emulated: KenwoodRadio) -> None:
        emulated.mode = "3"
        async with for_a_modem(tmp_path, emulated, ("USB",)) as radio:
            assert await radio.use_frequency(14_113_000) == "ok"
            assert emulated.frequency == "00014113000" and emulated.mode == "2"
            assert radio.works_on_hz == radio.frequency_hz == 14_113_000 and not radio.paused
            # Turned away by hand, in frequency and mode: brought back (decision 0157).
            emulated.frequency, emulated.mode = "00014113250", "3"
            await until(lambda: radio.paused)
            assert await radio.go_back() == "ok" and not radio.paused
            assert emulated.frequency == "00014113000" and emulated.mode == "2"
            assert radio.works_on_hz == 14_113_000 and radio.session_hz is None
            emulated.fixed = True  # a dial that is locked on the radio
            assert await radio.use_frequency(7_116_000) == "frequency_refused"
            assert radio.works_on_hz == 14_113_000 and not radio.paused
            assert radio.controller is not None and not radio.controller.holds

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


@pytest.mark.parametrize("moved_by_mode", [0, 1_500])
def test_a_refused_frequency_or_mode_counts_when_it_reads_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, moved_by_mode: int
) -> None:
    # The G90 answers a frequency with an error and takes it (decision 0090). Another
    # radio moves its dial with the mode, so the frequency is set once more.
    monkeypatch.setattr("pyrsos.gateway.radio.station.MODE_READ_S", 0)

    class Client:
        def __init__(self) -> None:
            self.hz, self.mode, self.sent = 7_000_000, "CW", list[str]()

        async def command(self, name: str, *args: str) -> dict[str, str]:
            self.sent.append(name)
            if name == "set_freq":
                self.hz = int(args[0])
                raise RigctldError("rigctld set_freq was refused (Hamlib error -9)", -9)
            if name == "set_mode":
                self.mode = args[0]
                self.hz += moved_by_mode
                raise RigctldError("rigctld set_mode was refused (Hamlib error -9)", -9)
            return {"Frequency": str(self.hz)} if name == "get_freq" else {"Mode": self.mode}

    async def go(emulated: KenwoodRadio) -> None:
        s = Station(tmp_path, policy=BOTH, timing=READBACK, modem=True, data_modes=("PKTUSB",))
        s.plug(emulated)
        await s.radio.open()
        client = Client()

        async def connection() -> Client:
            return client

        assert s.radio.ptt is not None
        real = s.radio.ptt.connection
        s.radio.ptt.connection = connection  # type: ignore[method-assign, assignment]
        try:
            assert await s.radio.use_frequency(14_113_000) == "ok"
            assert (s.radio.works_on_hz, s.radio.works_in) == (14_113_000, "PKTUSB")
            assert client.sent.count("set_freq") == (2 if moved_by_mode else 1)
            assert client.sent.count("set_mode") == 1
        finally:
            s.radio.ptt.connection = real  # type: ignore[method-assign]
            await s.radio.close()

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_a_radio_that_does_not_take_the_mode_is_left_in_its_own(tmp_path: Path) -> None:
    async def go(emulated: KenwoodRadio) -> None:
        emulated.mode, emulated.refused_modes = "1", ("2",)
        async with for_a_modem(tmp_path, emulated, ("USB",)) as radio:
            assert await radio.use_frequency() == "ok"
            assert radio.works_in == "LSB" and not radio.mode_fits and not radio.paused

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_the_mode_is_left_alone_where_the_operator_says_so(tmp_path: Path) -> None:
    async def go(emulated: KenwoodRadio) -> None:
        emulated.mode = "1"
        async with for_a_modem(tmp_path, emulated, ()) as radio:
            assert await radio.use_frequency() == "ok"
            assert emulated.mode == "1" and radio.mode_fits
        assert not any(c.startswith("MD") and c[2:] for c in emulated.heard)

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


@pytest.mark.parametrize(
    ("takes", "reports", "asked"),
    [
        ({"PKTUSB"}, {}, ["PKTUSB"]),
        ({"PKTUSB"}, {"PKTUSB": "USB"}, ["PKTUSB"]),  # USB after it would end the data mode
        ({"PKTUSB"}, {"PKTUSB": None}, ["PKTUSB"]),  # the radio cannot say
        ({"USB"}, {}, ["PKTUSB", "USB"]),
        (set(), {}, ["PKTUSB", "USB"]),
    ],
)
def test_the_next_mode_is_tried_only_where_the_first_was_not_taken(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    takes: set[str],
    reports: dict[str, str | None],
    asked: list[str],
) -> None:
    monkeypatch.setattr("pyrsos.gateway.radio.station.MODE_READ_S", 0)
    radio = Station(tmp_path, modem=True, data_modes=("PKTUSB", "USB")).radio

    class Client:
        mode = "CW"
        asked: list[str] = []

        async def command(self, name: str, *args: str) -> dict[str, str]:
            if name == "set_mode":
                self.asked.append(args[0])
                if args[0] in takes:
                    self.mode = args[0]
                return {}
            read = reports.get(self.mode, self.mode)
            return {} if read is None else {"Mode": read}

    client = Client()
    client.asked = []
    asyncio.run(radio._set_mode(client))  # type: ignore[arg-type]
    assert client.asked == asked and client.mode == ("CW" if not takes else asked[-1])


def test_which_modes_are_tried() -> None:
    with_data = SerialCaps(True, modes=frozenset({"USB", "PKTUSB"}))
    without = SerialCaps(True, modes=frozenset({"USB", "CW"}))
    assert data_modes("auto", with_data) == ("PKTUSB", "USB")
    assert data_modes("auto", without) == ("USB",)
    assert data_modes("USB", with_data) == ("USB",) and data_modes("keep", with_data) == ()


AWAY = 14_080_000


@asynccontextmanager
async def moving(
    tmp_path: Path, emulated: KenwoodRadio
) -> AsyncIterator[tuple[Station, list[Any]]]:
    async with working(tmp_path, emulated) as s:
        told: list[int | None] = []
        s.radio.on_working = told.append
        yield s, told


async def seen(radio: StationRadio) -> None:
    await radio._read_health()


def test_a_session_moves_the_dial_and_brings_it_back(tmp_path: Path) -> None:
    # Decision 0133: the frequency the operator chose stays the one the station calls on,
    # and the dial on its way is no pause.
    async def go(emulated: KenwoodRadio) -> None:
        async with moving(tmp_path, emulated) as (s, told):
            assert await s.radio.move(AWAY)
            assert int(emulated.frequency) == AWAY and told == [AWAY] and not s.radio.paused
            assert (s.radio.session_hz, s.radio.works_on_hz) == (AWAY, HERE)
            emulated.frequency = "00014090000"  # the operator looks elsewhere, and is back
            await seen(s.radio)
            assert s.radio.paused
            emulated.frequency = f"{AWAY:011d}"
            await seen(s.radio)
            assert told == [AWAY, None, AWAY]
            assert await s.radio.move(HERE)
            assert int(emulated.frequency) == HERE and s.radio.session_hz is None
            assert told[-1] == HERE and not s.radio.paused

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_a_move_never_takes_the_dial_from_the_operator(tmp_path: Path) -> None:
    async def go(emulated: KenwoodRadio) -> None:
        async with moving(tmp_path, emulated) as (s, told):
            emulated.frequency = "00007030000"  # turned since the last health read
            assert not await s.radio.move(AWAY)
            assert not await s.radio.move(HERE)
            assert int(emulated.frequency) == 7_030_000 and s.radio.paused
            assert s.radio.session_hz is None and told == [None]
            emulated.frequency = f"{HERE:011d}"  # the operator brings it back
            await seen(s.radio)
            assert told == [None, HERE]
            assert await s.radio.move(AWAY)
            emulated.frequency = "00007030000"
            assert not await s.radio.move(HERE)  # the session is over, the dial stays
            assert int(emulated.frequency) == 7_030_000 and s.radio.paused
            assert s.radio.place_hz == HERE  # where the station goes on

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_a_return_finds_the_dial_brought_back_by_hand(tmp_path: Path) -> None:
    async def go(emulated: KenwoodRadio) -> None:
        async with moving(tmp_path, emulated) as (s, told):
            assert await s.radio.move(AWAY)
            emulated.frequency = f"{HERE:011d}"
            await seen(s.radio)
            assert s.radio.paused  # the session is not here
            assert await s.radio.move(HERE)
            assert not s.radio.paused and told == [AWAY, None, HERE]

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_a_radio_that_does_not_take_the_frequency_of_a_move_stays(tmp_path: Path) -> None:
    async def go(emulated: KenwoodRadio) -> None:
        async with moving(tmp_path, emulated) as (s, told):
            emulated.fixed = True
            assert not await s.radio.move(AWAY)
            assert s.radio.session_hz is None and not s.radio.paused and not told
            assert await s.radio.move(HERE)

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_a_return_brings_back_a_radio_that_went_to_another_frequency(tmp_path: Path) -> None:
    class InSteps(KenwoodRadio):  # of 100 Hz
        def _answer(self, command: str) -> str | None:
            answer = super()._answer(command)
            self.frequency = self.frequency[:-2] + "00"
            return answer

    async def go(emulated: KenwoodRadio) -> None:
        async with moving(tmp_path, emulated) as (s, _):
            assert not await s.radio.move(AWAY + 50)
            assert int(emulated.frequency) == AWAY and s.radio.paused
            assert await s.radio.move(HERE)  # Pyrsos had moved it, not the operator
            assert int(emulated.frequency) == HERE and not s.radio.paused

    with InSteps() as emulated:
        run(lambda: go(emulated))


def test_a_move_sets_the_mode_again_on_a_radio_with_one_for_each_band(tmp_path: Path) -> None:
    class ByBand(KenwoodRadio):
        def _answer(self, command: str) -> str | None:
            answer = super()._answer(command)
            if command == f"FA{7_116_000:011d}":
                self.mode = "1"  # LSB, as it was left there
            return answer

    async def go(emulated: KenwoodRadio) -> None:
        async with for_a_modem(tmp_path, emulated, ("USB",)) as radio:
            assert await radio.use_frequency() == "ok" and radio.works_in == "USB"
            assert await radio.move(7_116_000)
            assert emulated.mode == "2" and not radio.paused
            emulated.mode = "3"  # CW, chosen by the operator on the session's frequency
            assert not await radio.move(14_074_000)
            assert emulated.mode == "3" and int(emulated.frequency) == 7_116_000

    with ByBand() as emulated:
        run(lambda: go(emulated))


def test_the_operators_choice_overtakes_a_move_that_waits(tmp_path: Path) -> None:
    async def go(emulated: KenwoodRadio) -> None:
        async with moving(tmp_path, emulated) as (s, _):
            controller = s.radio.controller
            assert controller is not None
            controller.holds.add("mode")  # a choice of the operator under way
            asked = asyncio.create_task(s.radio.move(AWAY))
            await asyncio.sleep(0.2)
            s.radio.work_on(7_116_000)
            controller.holds.discard("mode")
            assert not await asked and int(emulated.frequency) == HERE
            assert s.radio.session_hz is None and s.radio.works_on_hz == 7_116_000

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_a_tune_waits_for_the_end_of_a_transaction_without_holding_it(tmp_path: Path) -> None:
    async def go(emulated: KenwoodRadio) -> None:
        async with working(tmp_path, emulated) as s:
            controller = s.radio.controller
            assert controller is not None
            under_way = True
            s.radio.transaction = lambda: under_way
            asked = asyncio.create_task(s.radio.tune(HERE))
            await asyncio.sleep(0.3)
            assert not asked.done() and not controller.holds  # its bursts still go out
            await controller.request(request(500))
            with pytest.raises(TxDenied, match="busy"):
                async with s.radio.quiet("levels"):
                    pass
            under_way = False
            assert await (await asked) and emulated.tunes == 1

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))


def test_the_radio_goes_back_to_a_sessions_frequency_and_not_to_the_calling_one(
    tmp_path: Path,
) -> None:
    # Decision 0157: the session goes on where it had moved, and the choice stays.
    async def go(emulated: KenwoodRadio) -> None:
        async with for_a_modem(tmp_path, emulated, ("USB",)) as radio:
            assert await radio.go_back() == "no_frequency"  # none was chosen yet
            assert await radio.use_frequency(14_113_000) == "ok"
            assert await radio.move(14_118_000)
            emulated.frequency = "00014118400"
            await until(lambda: radio.paused)
            assert await radio.go_back() == "ok" and not radio.paused
            assert radio.frequency_hz == radio.session_hz == 14_118_000
            assert radio.works_on_hz == 14_113_000

    with KenwoodRadio() as emulated:
        run(lambda: go(emulated))
