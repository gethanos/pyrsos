# SPDX-License-Identifier: AGPL-3.0-or-later
"""Duty cycle and the simulated transmit controller: spec 13.3, Guide 4 (T2.6)."""

import asyncio
from dataclasses import dataclass

import pytest

from pyrsos.gateway.txcontrol import (
    DutyCycle,
    SimRadio,
    SimTransmitController,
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
    *, fraction: float = 1.0, listen_ms: int = 0, quiet_since: int = -1_000_000
) -> tuple[Simulation, SimRadio, SimTransmitController]:
    """A controller whose busy detector last reported the channel quiet at
    ``quiet_since`` (decision 0078)."""
    sim = Simulation(1)
    radio = SimRadio()
    policy = TxPolicy(frozenset({1}), {1: BAND}, DutyCycle(10_000, fraction, 60_000), listen_ms)
    clock = sim.add_station("A").clock
    ctl = SimTransmitController(clock, sim, radio, policy)
    ctl.adapter_ready()  # the adapter said READY (decision 0079)
    ctl.channel_assessed(False, quiet_since)
    return sim, radio, ctl


async def transmit(ctl: SimTransmitController, req: TxRequest = REQ) -> None:
    """Keys for just under the planned airtime, as an adapter that finishes on time."""
    async with await ctl.request(req):
        assert ctl.radio.keyed
        sim = ctl.scheduler
        assert isinstance(sim, Simulation)
        sim.run(until_ms=sim.now_ms + req.est_airtime_ms - 1)


def denied(ctl: SimTransmitController, req: TxRequest = REQ) -> str:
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
    assert not radio.keyed and ctl._active is None


def test_watchdog_ends_a_transmission_at_its_planned_airtime() -> None:
    sim, radio, ctl = setup()
    grant = asyncio.run(ctl.request(REQ))
    asyncio.run(grant.__aenter__())
    sim.run()  # nobody exits the grant; the watchdog fires at 2 s
    assert not radio.keyed and grant.cut_by_watchdog and grant.ended_at == 2_000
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
    ctl = SimTransmitController(sim.add_station("A").clock, sim, SimRadio(), policy)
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
    fresh = SimTransmitController(ctl.clock, sim, SimRadio(), ctl.policy)
    assert denied(fresh) == "adapter_unavailable"  # not ready yet (decision 0079)
    fresh.adapter_ready()
    assert denied(fresh) == "channel_unknown"  # nothing assessed yet
    blind = SimTransmitController(ctl.clock, sim, SimRadio(), ctl.policy, channel_sensing=False)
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
    assert ctl.recovered()
    asyncio.run(transmit(ctl))


def test_radio_fault_during_transmission() -> None:
    _, radio, ctl = setup()

    async def faulty() -> None:
        async with await ctl.request(REQ):
            ctl.radio_fault()
            assert not radio.keyed

    asyncio.run(faulty())
    assert ctl.inhibited == "radio_fault"
    assert not ctl.recovered()  # still unhealthy
    radio.healthy = True
    assert denied(ctl) == "inhibited"
    assert ctl.recovered()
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
    assert ctl.recovered()
    radio.healthy = False
    assert denied(ctl) == "radio_unhealthy"
    radio.healthy, radio.keyed = True, True  # keyed by something else
    assert denied(ctl) == "busy"
    assert not ctl.recovered()


@dataclass
class FailingPtt(SimRadio):
    """PTT commands that raise, as a serial link failing mid-transmission does
    (decision 0071)."""

    unkey_raises: bool = False
    hard_raises: bool = False
    readback_raises: bool = False

    def unkey(self) -> None:
        if self.unkey_raises:
            raise OSError("unkey: broken pipe")
        super().unkey()

    def hard_release(self) -> None:
        if self.hard_raises:
            raise OSError("RTS line: device gone")
        super().hard_release()


def failing_setup() -> tuple[FailingPtt, SimTransmitController]:
    sim = Simulation(1)
    radio = FailingPtt()
    policy = TxPolicy(frozenset({1}), {1: BAND}, DutyCycle(10_000, 1.0, 60_000), 0)
    ctl = SimTransmitController(sim.add_station("A").clock, sim, radio, policy)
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
            ctl.radio_fault()  # the hard release raises inside

    asyncio.run(keyed_then_fault())
    assert ctl.inhibited is not None and denied(ctl) == "inhibited"
    assert radio.keyed  # really still keyed: and nothing pretends otherwise
    assert not ctl.recovered()
    radio.hard_raises = False
    radio.hard_release()
    radio.healthy = True
    assert ctl.recovered()  # only once the radio reads back released and healthy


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
    ctl.radio_fault()
    ctl.adapter_fault("restarting")
    ctl.adapter_ready()
    assert denied(ctl) == "inhibited"  # the radio fault is still there
    radio.healthy = True
    assert ctl.recovered()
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
