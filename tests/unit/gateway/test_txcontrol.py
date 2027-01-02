# SPDX-License-Identifier: AGPL-3.0-or-later
"""Duty cycle and the transmit controller over a simulated radio: spec 13.3, Guide 4
(T2.6, T5.8)."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field

import pytest

from pyrsos.gateway.txcontrol import (
    DutyCycle,
    SimRadio,
    TxController,
    TxDenied,
    TxPolicy,
    TxRequest,
)
from pyrsos.sim import Simulation

BAND = (14_000_000, 14_350_000)
REQ = TxRequest(
    channel_profile=1, dial_hz=14_100_000, occupied_hz=(300, 2800), est_airtime_ms=2_000
)


# ----------------------------------------------------------------- duty cycle


def test_duty_budget_and_usage() -> None:
    d = DutyCycle(max_keydown_ms=10_000, fraction=0.25, window_ms=60_000)
    assert d.budget_ms == 15_000
    d.record(0, 10_000)
    assert d.used_ms(10_000) == 10_000
    assert d.used_ms(65_000) == 5_000  # the first 5 s left the window
    assert d.used_ms(70_000) == 0


def test_duty_allows_and_delays_rather_than_truncates() -> None:
    d = DutyCycle(max_keydown_ms=10_000, fraction=0.25, window_ms=60_000)
    d.record(0, 10_000)
    assert d.allows(10_000, 5_000)  # 10 + 5 = 15 s: exactly the budget
    assert not d.allows(10_000, 6_000)
    t = d.next_allowed_ms(10_000, 6_000)
    assert t is not None and d.allows(t, 6_000) and not d.allows(t - 1, 6_000)
    assert not d.allows(0, 10_001)  # longer than the key-down limit
    assert d.next_allowed_ms(0, 10_001) is None
    # 10 s used: a 9 s burst fits once 4 s of the old one left its window.
    assert not d.allows(0, 9_000) and d.next_allowed_ms(0, 9_000) == 55_000


def test_duty_never_exceeds_the_budget_under_greedy_use() -> None:
    d = DutyCycle(max_keydown_ms=8_000, fraction=0.3, window_ms=30_000)
    t = 0
    for _ in range(200):
        start = d.next_allowed_ms(t, 8_000)
        assert start is not None
        d.record(start, start + 8_000)
        t = start + 8_000
        for probe in range(max(0, t - 30_000), t + 1, 500):
            assert d.used_ms(probe) <= d.budget_ms


def test_duty_validation() -> None:
    for kw in (
        {"max_keydown_ms": 0, "fraction": 0.5},
        {"max_keydown_ms": 1, "fraction": 0.0},
        {"max_keydown_ms": 1, "fraction": 1.5},
    ):
        with pytest.raises(ValueError):
            DutyCycle(**kw)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        DutyCycle(1, 0.5, window_ms=0)
    with pytest.raises(ValueError):
        DutyCycle(1000, 0.5).record(10, 5)
    assert DutyCycle(1000, 0.5).next_allowed_ms(0, 1000) == 0


# ------------------------------------------------------------------ controller


def setup(
    *,
    fraction: float = 1.0,
    listen_ms: int = 0,
    quiet_since: int = -1_000_000,
    radio: SimRadio | None = None,
) -> tuple[Simulation, SimRadio, TxController]:
    """A controller whose busy detector last reported the channel quiet at
    ``quiet_since`` (decision 0078)."""
    sim = Simulation(1)
    radio = radio if radio is not None else SimRadio()
    policy = TxPolicy(frozenset({1}), {1: (BAND,)}, DutyCycle(10_000, fraction, 60_000), listen_ms)
    clock = sim.add_station("A").clock
    ctl = TxController(clock, sim, radio, policy)
    ctl.adapter_ready()  # the adapter said READY (decision 0079)
    ctl.channel_assessed(False, quiet_since)
    return sim, radio, ctl


async def transmit(ctl: TxController, req: TxRequest = REQ) -> None:
    """Keys for just under the planned airtime, as an adapter that finishes on time."""
    async with await ctl.request(req):
        assert ctl.radio.keyed
        sim = ctl.scheduler
        assert isinstance(sim, Simulation)
        sim.run(until_ms=sim.now_ms + req.est_airtime_ms - 1)


def recovered(ctl: TxController) -> bool:
    return asyncio.run(ctl.recovered())


def recover(ctl: TxController) -> str:
    return asyncio.run(ctl.recover())


def denied(ctl: TxController, req: TxRequest = REQ) -> str:
    with pytest.raises(TxDenied) as exc:
        asyncio.run(ctl.request(req))
    return exc.value.reason


def test_a_grant_keys_on_entry_and_unkeys_on_exit() -> None:
    sim, radio, ctl = setup()
    asyncio.run(transmit(ctl))
    assert not radio.keyed and radio.keyed_count == 1
    assert [what for _, what in ctl.log] == ["adapter ready", "keyed", "unkeyed end"]
    sim.run()  # the watchdog finds nothing left to cut


def test_unkeys_even_when_the_body_raises() -> None:
    _, radio, ctl = setup()

    async def failing() -> None:
        async with await ctl.request(REQ):
            raise RuntimeError("adapter failed")

    with pytest.raises(RuntimeError):
        asyncio.run(failing())
    assert not radio.keyed and ctl._grant is None


def test_watchdog_ends_a_transmission_at_its_planned_airtime() -> None:
    sim, radio, ctl = setup()
    grant = asyncio.run(ctl.request(REQ))
    asyncio.run(grant.__aenter__())
    sim.run()  # nobody exits the grant; the watchdog fires at 2 s
    assert not radio.keyed and grant.cut and grant.ended_at == 2_000
    asyncio.run(grant.__aexit__(None, None, None))  # a late exit changes nothing
    assert ctl.policy.duty.used_ms(2_000) == 2_000


def test_watchdog_caps_at_the_key_down_limit() -> None:
    sim, _, ctl = setup()
    assert denied(ctl, TxRequest(1, REQ.dial_hz, REQ.occupied_hz, 10_001)) == "max_keydown"


@pytest.mark.parametrize(
    ("req", "reason"),
    [
        (TxRequest(2, 14_100_000, (300, 2800), 1000), "not_authorized"),
        (TxRequest(1, 13_999_600, (300, 2800), 1000), "band"),  # low edge below the band
        (TxRequest(1, 14_348_000, (300, 2800), 1000), "band"),  # high edge above it
    ],
)
def test_authorization_and_band_edges(req: TxRequest, reason: str) -> None:
    assert denied(setup()[2], req) == reason


def test_band_needs_a_configured_channel_profile() -> None:
    sim = Simulation(1)
    policy = TxPolicy(frozenset({7}), {}, DutyCycle(10_000, 1.0))
    ctl = TxController(sim.add_station("A").clock, sim, SimRadio(), policy)
    ctl.adapter_ready()
    ctl.channel_assessed(False, 0)
    assert denied(ctl, TxRequest(7, 14_100_000, (300, 2800), 1000)) == "band"


def test_listen_period() -> None:
    sim, _, ctl = setup(listen_ms=500, quiet_since=0)
    sim.run(until_ms=400)
    assert denied(ctl) == "listen"
    sim.run(until_ms=500)
    asyncio.run(transmit(ctl))


def test_the_controller_keys_only_on_a_quiet_assessment() -> None:
    # Findings 30, 31, decision 0078: the busy detector applies the energy
    # threshold; the controller refuses on busy or unknown, ignores a late
    # assessment, and a controller declared without sensing keys on the rest.
    sim, _, ctl = setup()
    ctl.channel_assessed(True, 10)
    assert denied(ctl) == "channel_busy"
    ctl.channel_assessed(False, 5)  # made before the BUSY: late, ignored
    assert denied(ctl) == "channel_busy"
    ctl.channel_assessed(None, None)  # the adapter was lost
    assert denied(ctl) == "channel_unknown"
    fresh = TxController(ctl.clock, sim, SimRadio(), ctl.policy)
    assert denied(fresh) == "adapter_unavailable"  # not ready yet (decision 0079)
    fresh.adapter_ready()
    assert denied(fresh) == "channel_unknown"  # nothing assessed yet
    blind = TxController(ctl.clock, sim, SimRadio(), ctl.policy, channel_sensing=False)
    blind.adapter_ready()
    asyncio.run(transmit(blind))


def test_duty_cycle_denies_and_says_when() -> None:
    sim, _, ctl = setup(fraction=0.1)  # 6 s per minute
    asyncio.run(transmit(ctl))
    asyncio.run(transmit(ctl))
    asyncio.run(transmit(ctl))  # just under 6 s used
    assert ctl.policy.duty.used_ms(sim.now_ms) == 3 * 1_999
    assert denied(ctl) == "duty_cycle"
    at = ctl.retry_at(REQ)
    assert at is not None and at > sim.now_ms
    sim.run(until_ms=at)
    asyncio.run(transmit(ctl))


def test_one_transmission_at_a_time() -> None:
    _, _, ctl = setup()

    async def nested() -> str:
        async with await ctl.request(REQ):
            try:
                await ctl.request(REQ)
            except TxDenied as e:
                return e.reason
        return "none"

    assert asyncio.run(nested()) == "busy"


def test_conditions_are_checked_again_when_keying() -> None:
    _, radio, ctl = setup()
    grant = asyncio.run(ctl.request(REQ))
    radio.healthy = False
    with pytest.raises(TxDenied):
        asyncio.run(grant.__aenter__())
    assert not radio.keyed


def test_stuck_ptt_is_released_hard_and_inhibits() -> None:
    _, radio, ctl = setup()
    radio.stuck = True
    asyncio.run(transmit(ctl))
    assert not radio.keyed  # dropped by the direct path
    assert ctl.inhibited == "ptt_stuck"
    assert denied(ctl) == "inhibited"
    assert not recovered(ctl)  # held for the operator (decision 0096)
    assert recover(ctl) == "ok"
    asyncio.run(transmit(ctl))


def test_a_recovery_readback_that_finds_ptt_keyed_is_a_stuck_ptt() -> None:
    # The written lifecycle: a readback that finds PTT still keyed takes the fault
    # path, whoever asked for it. After a radio fault the radio answers again but
    # transmits: the inhibit becomes ptt_stuck, for the operator, and PTT is
    # released again by the direct path.
    _, radio, ctl = setup()
    radio.healthy = False
    ctl.radio_fault()
    radio.healthy = True
    radio.keyed = True  # transmitting, whatever keyed it
    assert not recovered(ctl)
    assert ctl.inhibited == "ptt_stuck"
    assert not radio.keyed  # released by the direct path
    assert denied(ctl) == "inhibited"


def test_radio_fault_during_transmission() -> None:
    _, radio, ctl = setup()

    async def faulty() -> None:
        async with await ctl.request(REQ):
            radio.healthy = False  # the connection manager lost the radio
            ctl.radio_fault()
            assert not radio.keyed

    asyncio.run(faulty())
    assert ctl.inhibited == "radio_fault"
    assert not recovered(ctl)  # still unhealthy
    radio.healthy = True
    assert denied(ctl) == "inhibited"
    assert recovered(ctl)
    asyncio.run(transmit(ctl))


def test_emergency_stop_and_unhealthy_radio() -> None:
    _, radio, ctl = setup()

    async def stopped() -> None:
        async with await ctl.request(REQ):
            await ctl.emergency_stop()
            assert not radio.keyed

    asyncio.run(stopped())
    assert ctl.inhibited == "emergency_stop"
    asyncio.run(ctl.emergency_stop())  # again, with nothing keyed
    assert not recovered(ctl)  # held for the operator (decision 0096)
    assert recover(ctl) == "ok"
    radio.healthy = False
    assert denied(ctl) == "radio_unhealthy"
    radio.healthy, radio.keyed = True, True  # keyed by something else
    assert denied(ctl) == "busy"
    assert not recovered(ctl)


@dataclass
class FailingPtt(SimRadio):
    """PTT commands that raise, as a serial link failing mid-transmission does
    (decision 0071)."""

    unkey_raises: bool = False
    hard_raises: bool = False
    readback_raises: bool = False

    async def unkey(self) -> None:
        if self.unkey_raises:
            raise OSError("unkey: broken pipe")
        await SimRadio.unkey(self)

    def release(self) -> None:
        if self.hard_raises:
            raise OSError("RTS line: device gone")
        SimRadio.release(self)

    async def released(self) -> bool:
        if self.readback_raises:
            raise OSError("read-back: no answer")
        return await SimRadio.released(self)


def failing_setup() -> tuple[FailingPtt, TxController]:
    sim = Simulation(1)
    radio = FailingPtt()
    policy = TxPolicy(frozenset({1}), {1: (BAND,)}, DutyCycle(10_000, 1.0, 60_000), 0)
    ctl = TxController(sim.add_station("A").clock, sim, radio, policy)
    ctl.adapter_ready()
    ctl.channel_assessed(False, -1_000_000)
    return radio, ctl


def test_a_failing_unkey_still_releases_and_inhibits() -> None:
    radio, ctl = failing_setup()
    radio.unkey_raises = True
    asyncio.run(transmit(ctl))
    assert not radio.keyed  # the direct path released it
    assert ctl.inhibited == "ptt_unverified" and denied(ctl) == "inhibited"
    assert any("unkey failed" in what for _, what in ctl.log)


def test_a_release_that_raises_never_clears_the_inhibit() -> None:
    radio, ctl = failing_setup()
    radio.unkey_raises = radio.hard_raises = True

    async def keyed_then_fault() -> None:
        async with await ctl.request(REQ):
            radio.healthy = False
            ctl.radio_fault()  # the hard release raises inside

    asyncio.run(keyed_then_fault())
    assert ctl.inhibited is not None and denied(ctl) == "inhibited"
    assert radio.keyed  # really still keyed: and nothing pretends otherwise
    assert not recovered(ctl)
    radio.hard_raises = False
    radio.release()
    radio.healthy = True
    assert recovered(ctl)  # only once the radio reads back released and healthy


def test_adapter_failure_aborts_and_ready_restores_only_its_own_latch() -> None:
    # Spec 13.3, decision 0071: RESTARTING or FAILED aborts the transmission and
    # stops new ones until READY; READY never clears a radio fault.
    _, radio, ctl = setup()

    async def failing_mid_burst() -> None:
        async with await ctl.request(REQ):
            ctl.adapter_fault("failed")
            assert not radio.keyed  # released at once

    asyncio.run(failing_mid_burst())
    assert denied(ctl) == "adapter_unavailable"
    ctl.adapter_ready()
    asyncio.run(transmit(ctl))  # working again
    radio.healthy = False
    ctl.radio_fault()
    ctl.adapter_fault("restarting")
    ctl.adapter_ready()
    assert denied(ctl) == "inhibited"  # the radio fault is still there
    radio.healthy = True
    assert recovered(ctl)
    asyncio.run(transmit(ctl))


def test_malformed_requests_never_reach_the_controller() -> None:
    # Finding 47, decision 0079: negative airtime would pass the duty cycle and
    # reversed offsets the band edges; neither can even be built.
    import pytest

    for bad in (
        dict(est_airtime_ms=-1),
        dict(est_airtime_ms=0),
        dict(occupied_hz=(2800, 300)),
        dict(occupied_hz=(300, 300)),
        dict(dial_hz=0),
    ):
        args = dict(channel_profile=1, dial_hz=14_100_000, occupied_hz=(300, 2800))
        args |= dict(est_airtime_ms=1_000) | bad
        with pytest.raises(ValueError):
            TxRequest(**args)  # type: ignore[arg-type]
    assert not DutyCycle(10_000, 1.0).allows(0, -5)  # and the duty cycle refuses it too


# ------------------------------------------------- a radio that takes time (T5.8)


class SlowRadio(SimRadio):
    """A real radio's PTT takes time: a command or a readback waits on the event
    loop, and each can be made to hang or fail."""

    def __init__(self) -> None:
        super().__init__()
        self.key_gate = asyncio.Event()
        self.key_gate.set()
        self.readback_gate = asyncio.Event()
        self.readback_gate.set()
        self.unkey_gate = asyncio.Event()
        self.unkey_gate.set()
        self.key_raises = False

    async def key(self) -> None:
        await self.key_gate.wait()
        if self.key_raises:
            raise OSError("set_ptt: timeout")
        await SimRadio.key(self)

    async def unkey(self) -> None:
        await self.unkey_gate.wait()
        await SimRadio.unkey(self)

    async def released(self) -> bool:
        await self.readback_gate.wait()
        return await SimRadio.released(self)


def loop_controller(radio: SimRadio) -> TxController:
    from pyrsos.gateway.clock import SystemClock
    from pyrsos.gateway.txcontrol import LoopScheduler

    clock = SystemClock()
    scheduler = LoopScheduler(clock)
    policy = TxPolicy(frozenset({1}), {1: (BAND,)}, DutyCycle(10_000, 1.0, 60_000), 0)
    ctl = TxController(clock, scheduler, radio, policy, spawn=scheduler.spawn)
    ctl.adapter_ready()
    ctl.channel_assessed(False, -1_000_000)
    return ctl


def test_the_watchdog_cuts_a_key_command_that_hangs() -> None:
    # The watchdog is armed before the radio is keyed: a key command that hangs
    # past the planned airtime is still cut. When the hung command keys the radio
    # after all, after the unkey, the radio is released by the direct path and
    # transmission inhibited until recovery reads it back released.
    async def go() -> None:
        radio = SlowRadio()
        ctl = loop_controller(radio)
        radio.key_gate.clear()
        req = TxRequest(1, 14_100_000, (300, 2800), est_airtime_ms=100)
        grant = await ctl.request(req)
        entering = asyncio.ensure_future(grant.__aenter__())
        await asyncio.sleep(0.3)
        assert grant.cut and not grant.keyed
        radio.key_gate.set()  # the hung command finally keys the radio
        with pytest.raises(TxDenied) as e:
            await entering
        assert e.value.reason == "key_timeout"
        assert not radio.keyed  # released, not left keyed with no grant
        assert ctl.inhibited == "ptt_unverified"
        assert await ctl.recovered()

    asyncio.run(go())


def test_nothing_keys_while_an_earlier_key_command_is_still_out() -> None:
    # The watchdog cuts a grant whose key command hangs; its unkey and readback
    # succeed. The key command is still out and may yet key the radio, so no
    # other grant and no recovery may go ahead until it returns.
    async def go() -> None:
        radio = SlowRadio()
        ctl = loop_controller(radio)
        radio.key_gate.clear()
        req = TxRequest(1, 14_100_000, (300, 2800), est_airtime_ms=100)
        grant = await ctl.request(req)
        entering = asyncio.ensure_future(grant.__aenter__())
        await asyncio.sleep(0.3)  # the watchdog fired; its readback said released
        assert grant.cut and ctl._grant is None and not radio.keyed
        assert ctl.inhibited is None
        with pytest.raises(TxDenied) as e:
            await ctl.request(req)  # the gap: before the original key returns
        assert e.value.reason == "busy"
        assert not await ctl.recovered()
        assert radio.keyed_count == 0  # nothing keyed it meanwhile
        radio.key_gate.set()  # the late command keys the radio after all
        with pytest.raises(TxDenied):
            await entering
        assert not radio.keyed and ctl.inhibited == "ptt_unverified"
        assert radio.keyed_count == 1  # only the late command ever keyed it
        assert await ctl.recovered()
        async with await ctl.request(req):  # verified released: free again
            assert radio.keyed

    asyncio.run(go())


def test_a_cancelled_key_command_drops_and_inhibits() -> None:
    # Cancelled while the key command is out (a shutdown, say): the radio may be
    # keyed or not, so PTT is released, transmission inhibited, the count of key
    # commands out back to zero, and nothing stays busy.
    async def go() -> None:
        radio = SlowRadio()
        ctl = loop_controller(radio)
        radio.key_gate.clear()
        grant = await ctl.request(REQ)
        entering = asyncio.ensure_future(grant.__aenter__())
        await asyncio.sleep(0.05)
        entering.cancel()
        with pytest.raises(asyncio.CancelledError):
            await entering
        assert ctl.inhibited == "ptt_unverified" and ctl._in_flight == 0
        assert ctl._grant is None and not radio.keyed
        assert any("key cancelled" in what for _, what in ctl.log)
        assert await ctl.recovered()
        radio.key_gate.set()
        async with await ctl.request(REQ):
            assert radio.keyed

    asyncio.run(go())


def test_a_cancelled_unkey_drops_and_inhibits() -> None:
    # Cancelled while the unkey command is out: it may not have reached the radio,
    # so PTT is released by the direct path, transmission inhibited, and the grant
    # does not stay active with its unkey marked as started.
    async def go() -> None:
        radio = SlowRadio()
        ctl = loop_controller(radio)
        grant = await ctl.request(REQ)
        await grant.__aenter__()
        radio.unkey_gate.clear()
        ending = asyncio.ensure_future(grant.__aexit__(None, None, None))
        await asyncio.sleep(0.05)
        assert radio.keyed  # the unkey command has not reached the radio
        ending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await ending
        assert not radio.keyed  # released by the direct path
        assert ctl.inhibited == "ptt_unverified" and ctl._grant is None
        assert ctl._in_flight == 0
        assert any("unkey cancelled" in what for _, what in ctl.log)
        radio.unkey_gate.set()
        assert await ctl.recovered()
        async with await ctl.request(REQ):
            assert radio.keyed

    asyncio.run(go())


def test_a_cancelled_readback_drops_and_inhibits() -> None:
    # Cancelled before PTT was verified released: the grant must not stay active
    # for ever with its unkey marked as started, which no watchdog would end.
    async def go() -> None:
        radio = SlowRadio()
        ctl = loop_controller(radio)
        grant = await ctl.request(REQ)
        await grant.__aenter__()
        radio.readback_gate.clear()
        ending = asyncio.ensure_future(grant.__aexit__(None, None, None))
        await asyncio.sleep(0.05)
        ending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await ending
        assert ctl.inhibited == "ptt_unverified" and ctl._grant is None
        assert ctl._in_flight == 0 and not radio.keyed
        assert any("read-back cancelled" in what for _, what in ctl.log)
        radio.readback_gate.set()
        assert await ctl.recovered()

    asyncio.run(go())


def test_a_key_command_that_fails_drops_and_inhibits() -> None:
    async def go() -> None:
        radio = SlowRadio()
        radio.key_raises = True
        ctl = loop_controller(radio)
        grant = await ctl.request(REQ)
        with pytest.raises(TxDenied) as e:
            async with grant:
                pass
        assert e.value.reason == "radio_unhealthy"
        assert ctl.inhibited == "ptt_unverified" and not radio.keyed
        assert any("key failed" in what for _, what in ctl.log)

    asyncio.run(go())


def test_nothing_keys_while_ptt_is_being_read_back() -> None:
    # A real readback takes time (T5.8); until it says released, the radio may
    # still be transmitting, so no other grant may key.
    async def go() -> None:
        radio = SlowRadio()
        ctl = loop_controller(radio)
        async with await ctl.request(REQ):
            pass
        radio.readback_gate.clear()
        first = await ctl.request(REQ)
        await first.__aenter__()
        ending = asyncio.ensure_future(first.__aexit__(None, None, None))
        await asyncio.sleep(0.05)
        with pytest.raises(TxDenied) as e:
            await ctl.request(REQ)
        assert e.value.reason == "busy"
        radio.readback_gate.set()
        await ending
        async with await ctl.request(REQ):  # verified released: free again
            pass

    asyncio.run(go())


def test_a_readback_that_fails_or_times_out_inhibits() -> None:
    radio, ctl = failing_setup()
    radio.readback_raises = True  # rigctld timed out, or the answer was unreadable
    asyncio.run(transmit(ctl))
    assert ctl.inhibited == "ptt_unverified" and denied(ctl) == "inhibited"
    assert any("read-back failed" in what for _, what in ctl.log)
    assert not recovered(ctl)  # still cannot read it: stays inhibited
    radio.readback_raises = False
    assert recovered(ctl)


def test_every_change_of_the_inhibit_is_told_once() -> None:
    # Whoever lifts it: a page that is told of the fault alone shows it for ever.
    radio, ctl = failing_setup()
    told: list[tuple[str | None, str]] = []

    def hear(reason: str | None, detail: str) -> None:
        assert not radio.keyed  # PTT is released first
        told.append((reason, detail))

    ctl.on_inhibit = hear
    radio.readback_raises = True
    asyncio.run(transmit(ctl))
    unverified = ("ptt_unverified", "PTT read-back failed: read-back: no answer")
    assert told == [unverified]
    assert not recovered(ctl) and told == [unverified]  # as before: nothing new
    radio.readback_raises = False
    assert recovered(ctl) and told == [unverified, (None, "")]
    asyncio.run(ctl.emergency_stop())
    ctl.radio_fault()  # held as it is
    assert told[2:] == [("emergency_stop", "")]
    assert asyncio.run(ctl.recover()) == "ok" and told[3:] == [(None, "")]


def test_a_listener_that_fails_changes_nothing() -> None:
    radio, ctl = failing_setup()

    def fails(reason: str | None, detail: str) -> None:
        raise OSError("the log's disk is full")

    ctl.on_inhibit = fails
    radio.unkey_raises = True
    asyncio.run(transmit(ctl))
    assert not radio.keyed and ctl.inhibited == "ptt_unverified"
    radio.unkey_raises = False
    assert recovered(ctl) and ctl.inhibited is None


def test_recovery_waits_for_a_readback_still_in_progress() -> None:
    # A fault during a transmission's readback inhibits at once; recovery may not
    # start a second readback and clear the inhibit while the first still runs.
    async def go() -> None:
        radio = SlowRadio()
        ctl = loop_controller(radio)
        grant = await ctl.request(REQ)
        await grant.__aenter__()
        radio.readback_gate.clear()
        ending = asyncio.ensure_future(grant.__aexit__(None, None, None))
        await asyncio.sleep(0.05)
        radio.healthy = False
        ctl.radio_fault()  # during the readback
        radio.healthy = True
        # Refused at once, without a second readback that would wait on the first.
        assert not await asyncio.wait_for(ctl.recovered(), 0.5)
        assert ctl.inhibited == "radio_fault"
        radio.readback_gate.set()
        await ending
        assert await ctl.recovered()  # now one readback, alone, decides

    asyncio.run(go())


def test_a_fault_during_the_recovery_readback_keeps_the_inhibit() -> None:
    # Recovery's readback began before the fault; its "released" says nothing about
    # the radio after it, so it must not clear the newer fault's inhibit.
    async def go() -> None:
        radio = SlowRadio()
        ctl = loop_controller(radio)
        ctl.radio_fault()
        for fault in ("radio_fault", "ptt_unverified"):
            radio.readback_gate.clear()
            recovering = asyncio.ensure_future(ctl.recovered())
            await asyncio.sleep(0.05)
            ctl.inhibit(fault)  # during the recovery's readback
            radio.readback_gate.set()
            assert not await recovering  # the readback said released, but too early
            assert ctl.inhibited == fault
        assert await ctl.recovered()  # a readback begun after the faults decides

    asyncio.run(go())


def test_a_fault_during_the_operators_recovery_keeps_the_held_inhibit() -> None:
    async def go() -> None:
        radio = SlowRadio()
        ctl = loop_controller(radio)
        await ctl.emergency_stop()
        for fault in ("radio_fault", "emergency_stop"):
            radio.readback_gate.clear()
            recovering = asyncio.ensure_future(ctl.recover())
            await asyncio.sleep(0.05)
            ctl.inhibit(fault)  # during the recovery's readback
            radio.readback_gate.set()
            assert await recovering == "ptt_unverified"
            assert ctl.inhibited == "emergency_stop"  # held, whatever came after
        assert await ctl.recover() == "ok"

    asyncio.run(go())


def test_a_held_inhibit_keeps_its_reason_over_a_later_fault() -> None:
    # Decision 0096: a later fault does all the fault path does, but an inhibit
    # held for the operator is never turned into one the gateway lifts itself.
    _, radio, ctl = setup()
    asyncio.run(ctl.emergency_stop())
    radio.healthy = False
    ctl.radio_fault()
    assert ctl.inhibited == "emergency_stop"
    assert ("radio_fault while inhibited emergency_stop") in [w for _, w in ctl.log]
    radio.healthy = True
    assert not recovered(ctl)  # the gateway's own recovery leaves it
    assert ctl.inhibited == "emergency_stop"
    _, radio, ctl = setup()
    radio.stuck = True
    asyncio.run(transmit(ctl))
    assert ctl.inhibited == "ptt_stuck"
    ctl.radio_fault()
    assert ctl.inhibited == "ptt_stuck"  # held over a fault the gateway lifts
    asyncio.run(ctl.emergency_stop())
    assert ctl.inhibited == "emergency_stop"  # the operator's stop goes over it
    ctl.inhibit("ptt_stuck")
    assert ctl.inhibited == "emergency_stop"  # and stays


class NoRelease(SimRadio):
    """A radio whose direct release does not take: a stuck relay."""

    def release(self) -> None:
        pass


def test_the_operators_recovery_refuses_without_touching_the_inhibit() -> None:
    _, radio, ctl = setup()
    assert recover(ctl) == "not_inhibited"
    asyncio.run(ctl.emergency_stop())
    radio.healthy = False
    assert recover(ctl) == "radio_unhealthy"
    assert ctl.inhibited == "emergency_stop"
    radio.healthy = True
    radio.keyed = True  # keyed by something else since the stop
    assert recover(ctl) == "ok"  # released again first, then read back
    assert not radio.keyed and ctl.inhibited is None
    asyncio.run(transmit(ctl))
    # A release that does not take: PTT reads keyed, the fault path runs again.
    _, radio, ctl = setup(radio=NoRelease())
    asyncio.run(ctl.emergency_stop())
    radio.keyed = True
    assert recover(ctl) == "ptt_stuck"
    assert ctl.inhibited == "emergency_stop"  # the stop stays over ptt_stuck


def test_nothing_keys_and_no_second_recovery_starts_while_one_runs() -> None:
    async def go() -> None:
        radio = SlowRadio()
        ctl = loop_controller(radio)
        await ctl.emergency_stop()
        radio.readback_gate.clear()
        recovering = asyncio.ensure_future(ctl.recover())
        await asyncio.sleep(0.05)
        assert await ctl.recover() == "radio_busy"
        with pytest.raises(TxDenied):
            await ctl.request(REQ)  # still inhibited until the readback passes
        radio.readback_gate.set()
        assert await recovering == "ok"

    asyncio.run(go())


def test_a_station_without_a_modem_waits_for_no_adapter_and_senses_no_channel() -> None:
    # Decision 0089: nothing to wait for and no busy detector; the policy, the
    # radio's health and the inhibit still decide.
    sim = Simulation(1)
    radio = SimRadio()
    policy = TxPolicy(frozenset({1}), {1: (BAND,)}, DutyCycle(10_000, 1.0, 60_000), 0)
    ctl = TxController(sim.add_station("A").clock, sim, radio, policy, modem=False)
    assert ctl.adapter_down is None and not ctl.channel_sensing
    asyncio.run(transmit(ctl))  # no adapter_ready, no channel assessment
    assert radio.keyed_count == 1
    radio.healthy = False
    assert denied(ctl) == "radio_unhealthy"
    radio.healthy = True
    other = TxRequest(2, 14_100_000, (300, 2800), 1_000)
    assert denied(ctl, other) == "not_authorized"


def test_idle_means_no_grant_and_nothing_in_flight() -> None:
    async def go() -> None:
        radio = SlowRadio()
        ctl = loop_controller(radio)
        assert ctl.idle
        grant = await ctl.request(REQ)
        await grant.__aenter__()
        assert not ctl.idle  # a grant holds the radio
        radio.readback_gate.clear()
        ending = asyncio.ensure_future(grant.__aexit__(None, None, None))
        await asyncio.sleep(0.05)
        assert not ctl.idle  # its readback is in flight
        radio.readback_gate.set()
        await ending
        assert ctl.idle

    asyncio.run(go())


def test_the_loop_scheduler_runs_actions_at_their_time_and_keeps_tasks() -> None:
    from pyrsos.gateway.clock import SystemClock
    from pyrsos.gateway.txcontrol import LoopScheduler

    async def go() -> None:
        clock = SystemClock()
        scheduler = LoopScheduler(clock)
        fired: list[int] = []
        start = clock.monotonic_ms()
        scheduler.schedule(start + 100, lambda: fired.append(clock.monotonic_ms() - start))
        scheduler.schedule(start - 50, lambda: fired.append(-1))  # in the past: at once
        done = asyncio.Event()

        async def work() -> None:
            done.set()

        scheduler.spawn(work())
        await asyncio.sleep(0.2)
        assert done.is_set() and fired[0] == -1 and 90 <= fired[1] < 200

    asyncio.run(go())


# ----------------------------------------------------------------------- tunes

TUNE = TxRequest(
    channel_profile=1, dial_hz=14_200_000, occupied_hz=(-3_000, 3_000), est_airtime_ms=10_000
)


@dataclass(slots=True)
class SlowReads(SimRadio):
    """Each readback takes half a second of the simulation's time, so a tune that
    lasts many readbacks runs into the controller's watchdog."""

    sim: Simulation | None = None
    held: list[str] = field(default_factory=list)  # what a request got during the tune

    async def released(self) -> bool:
        assert self.sim is not None
        self.sim.run(until_ms=self.sim.now_ms + 500)
        return await SimRadio.released(self)


def tuned(ctl: TxController, req: TxRequest = TUNE) -> bool:
    async def go() -> bool:
        return await (await ctl.request(req)).tune()

    return asyncio.run(go())


def test_a_tune_ends_when_the_radio_reads_back_released() -> None:
    # The radio ends its tune; the controller only reads PTT back until it does,
    # and never unkeys it (decision 0090).
    sim, radio, ctl = setup()
    radio.tune_length = 3
    assert tuned(ctl)
    assert radio.tuned_at == [14_200_000] and radio.tune_reads == 0
    assert ctl.idle and ctl.inhibited is None
    assert [what for _, what in ctl.log] == ["adapter ready", "tuning", "tuned"]
    sim.run()  # the watchdog finds the tune ended


@pytest.mark.parametrize("tunes", [True, False])
def test_a_refused_tune_goes_by_ptt_read_back(tunes: bool) -> None:
    # Decision 0159: the G90 answered the tuner's command with a timeout and tuned all the
    # same. The gateway took it for a fault, read PTT keyed, and nothing could be
    # transmitted until the operator recovered it.
    _, radio, ctl = setup()
    radio.tune_length, radio.tune_answer = 3 if tunes else 0, "refused (Hamlib error -5)"
    if tunes:
        assert tuned(ctl)
    else:
        with pytest.raises(TxDenied) as denied:
            tuned(ctl)
        assert denied.value.reason == "tune_refused"
        assert str(denied.value.__cause__) == "refused (Hamlib error -5)"
    assert ctl.idle and ctl.inhibited is None
    assert ctl.log[-1][1] == ("tuned" if tunes else "tune refused")


def test_the_simulated_radio_keeps_a_stuck_tune_keyed() -> None:
    async def go() -> None:
        radio = SimRadio(stuck=True, tune_length=1, tune_answer="refused")
        await radio.dial(14_200_000)
        assert await radio.tune() == "refused"
        assert [await radio.released() for _ in range(3)] == [False] * 3

    asyncio.run(go())


@dataclass(slots=True)
class Asks(SlowReads):
    """At each readback of a tune, asks the controller for another transmission."""

    ctl: TxController | None = None

    async def released(self) -> bool:
        assert self.ctl is not None
        try:
            await self.ctl.request(REQ)
        except TxDenied as e:
            self.held.append(e.reason)
        else:
            self.held.append("granted")
        return await SlowReads.released(self)


def test_a_tune_holds_the_radio_until_it_ends() -> None:
    sim, _, ctl = setup()
    radio = Asks(sim=sim, tune_length=4, ctl=ctl)
    ctl.radio = radio
    assert tuned(ctl)
    assert radio.held == ["busy"] * 5  # four readbacks keyed, the fifth released


def test_a_tune_is_checked_like_any_transmission() -> None:
    _, radio, ctl = setup()
    outside = TxRequest(1, 14_349_000, (-3_000, 3_000), 10_000)  # its carrier past the edge
    with pytest.raises(TxDenied) as exc:
        tuned(ctl, outside)
    assert exc.value.reason == "band" and radio.tuned_at == []
    _, radio, ctl = setup(fraction=0.2)  # 12 s in the minute
    ctl.policy.duty.record(-5_000, -1_000)  # 4 s used: the reserved 10 s no longer fit
    with pytest.raises(TxDenied) as exc:
        tuned(ctl)
    assert exc.value.reason == "duty_cycle" and radio.tuned_at == []


def test_a_tune_past_the_key_down_limit_is_an_overrun_the_radio_ends() -> None:
    # At the limit the fault path runs as tune_overrun: inhibited, released by the
    # direct path, but the radio may go on tuning. A readback that still finds it
    # keyed keeps tune_overrun; once it reads released, transmission returns.
    sim, _, ctl = setup()
    radio = SlowReads(sim=sim, tune_length=100)  # 50 s of readbacks, past the 10 s limit
    ctl.radio = radio
    assert not tuned(ctl)
    assert ctl.inhibited == "tune_overrun" and ctl.idle
    assert ("tuned" not in [what for _, what in ctl.log]) and radio.tune_reads > 0
    assert not recovered(ctl)  # the radio is still tuning
    assert ctl.inhibited == "tune_overrun"
    # The operator's recovery while it tunes says so and leaves tune_overrun,
    # which the gateway lifts once the tune ends (decisions 0090, 0096).
    assert recover(ctl) == "tune_in_progress"
    assert ctl.inhibited == "tune_overrun"
    radio.tune_reads = 0  # its tune ends
    assert recovered(ctl) and ctl.inhibited is None


@dataclass(slots=True)
class SlowDial(SimRadio):
    """Setting the dial takes ``dial_ms`` of the simulation's time, as the G90's
    frequency command takes seconds; ``during`` runs meanwhile."""

    sim: Simulation | None = None
    dial_ms: int = 0
    during: Callable[[], None] | None = None

    async def dial(self, dial_hz: int) -> None:
        assert self.sim is not None
        self.sim.run(until_ms=self.sim.now_ms + self.dial_ms)
        if self.during is not None:
            self.during()
        await SimRadio.dial(self, dial_hz)


def test_a_fault_while_the_dial_is_set_never_starts_the_tuner() -> None:
    # On the G90 the 1 s limit ran out while the frequency was still being set,
    # and the tuner was started after the inhibit. A fault while the dial is set
    # ends the grant there: the tuner is never started, the radio is free again
    # and the inhibit holds (decision 0090).
    sim, _, ctl = setup()
    radio = SlowDial(sim=sim, dial_ms=1_500, during=ctl.radio_fault)  # the radio fails
    ctl.radio = radio
    assert not tuned(ctl)
    assert radio.tuned_at == [] and not radio.keyed
    assert ctl.idle and ctl._grant is None
    assert ctl.inhibited == "radio_fault"
    assert denied(ctl) == "inhibited"


def test_setting_the_dial_is_not_key_down_time() -> None:
    # The dial takes longer than the 10 s key-down limit: no carrier yet, so no
    # overrun; the limit counts from the tuner's start.
    sim, _, ctl = setup()
    radio = SlowDial(sim=sim, dial_ms=12_000, tune_length=2)
    ctl.radio = radio
    assert tuned(ctl)
    assert radio.tuned_at == [14_200_000] and ctl.inhibited is None


def test_an_adapter_fault_while_the_dial_is_set_never_starts_the_tuner() -> None:
    # An adapter fault ends no grant by itself; once the dial is set the tune is
    # checked again, and the tuner is never started: the grant is released and
    # the adapter's latch keeps refusing until it reports READY.
    sim, _, ctl = setup()
    radio = SlowDial(sim=sim, dial_ms=1_500, during=lambda: ctl.adapter_fault("failed"))
    ctl.radio = radio
    with pytest.raises(TxDenied) as exc:
        tuned(ctl)
    assert exc.value.reason == "adapter_unavailable"
    assert radio.tuned_at == [] and not radio.keyed
    assert ctl.idle and ctl._grant is None
    assert ctl.adapter_down == "failed" and denied(ctl) == "adapter_unavailable"


@dataclass(slots=True)
class FailsAdapter(SlowReads):
    """At the first readback of a tune, the adapter reports a fault."""

    ctl: TxController | None = None

    async def released(self) -> bool:
        if self.ctl is not None and self.ctl.adapter_down is None:
            self.ctl.adapter_fault("restarting")
        return await SlowReads.released(self)


def test_an_adapter_fault_during_a_tune_leaves_the_tune_to_the_radio() -> None:
    # Nothing the controller sends would end a tune, and a readback that still
    # found the radio tuning must not count as a stuck PTT: the tune completes,
    # and the adapter's latch refuses what comes next (decision 0090).
    sim, _, ctl = setup()
    radio = FailsAdapter(sim=sim, tune_length=3, ctl=ctl)
    ctl.radio = radio
    assert tuned(ctl)
    sim.run()
    assert ctl.inhibited is None and "unkeyed" not in " ".join(w for _, w in ctl.log)
    assert ctl.adapter_down == "restarting" and denied(ctl) == "adapter_unavailable"


# --------------------------------------------- a system that is not tested (decision 0182)


def test_nothing_is_keyed_before_an_untested_system_is_confirmed() -> None:
    sim, radio, ctl = setup()
    ctl.unconfirmed = True
    by_hand = TxRequest(1, 14_100_000, (300, 2_800), 2_000, by_hand=True, anyway=True)
    for request in (REQ, by_hand):
        assert denied(ctl, request) == "not_confirmed"
    assert not radio.keyed and ctl.inhibited is None  # it is no fault
    ctl.unconfirmed = False
    asyncio.run(transmit(ctl))
    assert not radio.keyed and ctl.policy.duty.used_ms(sim.now_ms) > 0


def test_a_grant_from_before_is_not_keyed_either() -> None:
    _, radio, ctl = setup()

    async def go() -> None:
        grant = await ctl.request(REQ)
        ctl.unconfirmed = True
        with pytest.raises(TxDenied, match="not_confirmed"):
            async with grant:
                raise AssertionError("keyed")

    asyncio.run(go())
    assert not radio.keyed
