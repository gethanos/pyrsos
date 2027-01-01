# SPDX-License-Identifier: AGPL-3.0-or-later
"""The one rule for every early end of a transmission (decision 0119): the modem
stops, PTT is released and read back, and the grant is marked so that its burst
counts as not sent."""

import asyncio
from collections.abc import Callable

import pytest

from pyrsos.gateway.txcontrol import Grant, SimRadio, TxController, TxDenied, TxRequest
from tests.unit.gateway.test_txcontrol import REQ, SlowRadio, loop_controller, setup

SHORT = TxRequest(1, REQ.dial_hz, REQ.occupied_hz, est_airtime_ms=100)


class Readbacks(SimRadio):
    """Counts how often PTT is read back; ``reads_keyed``: as if it had not dropped."""

    reads = 0
    reads_keyed = False

    async def released(self) -> bool:
        self.reads += 1
        return not self.reads_keyed and await SimRadio.released(self)


def emergency(ctl: TxController) -> None:
    asyncio.run(ctl.emergency_stop())


EARLY: dict[str, tuple[Callable[[TxController], None], str | None]] = {
    "watchdog": (lambda ctl: ctl._watchdog(ctl._grant), None),  # type: ignore[arg-type]
    "adapter fault": (lambda ctl: ctl.adapter_fault("failed"), None),
    "radio fault": (lambda ctl: ctl.radio_fault(), "radio_fault"),
    "emergency stop": (emergency, "emergency_stop"),
    "another fault": (lambda ctl: ctl.inhibit("ptt_unverified"), "ptt_unverified"),
}


@pytest.mark.parametrize("cause", EARLY)
def test_every_early_end_follows_the_one_rule(cause: str) -> None:
    radio = Readbacks()
    _, _, ctl = setup(radio=radio)
    stops: list[bool] = []
    ctl.on_cut = lambda: stops.append(radio.keyed)
    grant = asyncio.run(ctl.request(REQ))
    asyncio.run(grant.__aenter__())
    end, inhibit = EARLY[cause]
    end(ctl)
    assert stops == [False]  # the modem stopped once, in the same step as PTT
    assert grant.cut and not radio.keyed and radio.reads == 1
    assert ctl.inhibited == inhibit and ctl.idle
    asyncio.run(grant.__aexit__(None, None, None))  # what held the grant leaves it
    assert stops == [False] and radio.reads == 1 and radio.keyed_count == 1


@pytest.mark.parametrize("cause", EARLY)
def test_ptt_that_reads_keyed_after_an_early_end_is_stuck(cause: str) -> None:
    radio = Readbacks()
    radio.reads_keyed = True
    _, _, ctl = setup(radio=radio)
    grant = asyncio.run(ctl.request(REQ))
    asyncio.run(grant.__aenter__())
    EARLY[cause][0](ctl)
    # The operator's stop keeps its reason (decision 0096); both are the operator's.
    assert ctl.inhibited == ("emergency_stop" if cause == "emergency stop" else "ptt_stuck")


def test_a_transmissions_own_end_is_no_early_end_even_if_the_unkey_fails() -> None:
    class FailingUnkey(SimRadio):
        async def unkey(self) -> None:
            raise OSError("set_ptt: timeout")

    for radio, inhibit in ((SimRadio(), None), (FailingUnkey(), "ptt_unverified")):
        _, _, ctl = setup(radio=radio)
        stops: list[int] = []
        ctl.on_cut = lambda stops=stops: stops.append(1)  # type: ignore[misc]
        grant = asyncio.run(ctl.request(REQ))
        asyncio.run(grant.__aenter__())
        asyncio.run(grant.__aexit__(None, None, None))
        assert not grant.cut and not stops and ctl.inhibited == inhibit


def test_a_modem_that_cannot_be_stopped_does_not_keep_ptt() -> None:
    radio = Readbacks()
    _, _, ctl = setup(radio=radio)

    def broken() -> None:
        raise RuntimeError("no answer")

    ctl.on_cut = broken
    asyncio.run(asyncio.run(ctl.request(REQ)).__aenter__())
    ctl.radio_fault()
    assert not radio.keyed and radio.reads == 1 and ctl.inhibited == "radio_fault"
    assert any("stopping the modem failed: no answer" in what for _, what in ctl.log)


class CountedSlowRadio(SlowRadio):
    reads = 0

    async def released(self) -> bool:
        self.reads += 1
        return await SlowRadio.released(self)


@pytest.mark.parametrize("fails", [False, True])
@pytest.mark.parametrize("still_reading", [False, True])
def test_a_late_key_is_released_and_read_back(still_reading: bool, fails: bool) -> None:
    # The key command returns, or fails, after its grant has ended: it may have keyed
    # the radio after the release. ``still_reading``: the readback of the first
    # end has not finished, so it began too early to say anything.
    async def go() -> None:
        radio = CountedSlowRadio()
        ctl = loop_controller(radio)
        radio.key_gate.clear()
        radio.key_raises = fails
        if still_reading:
            radio.readback_gate.clear()
        entered = False

        async def transmit() -> None:
            nonlocal entered
            async with await ctl.request(SHORT):
                entered = True  # where the sound would be played

        sending = asyncio.ensure_future(transmit())
        async with asyncio.timeout(10):
            while not radio.reads:  # until the watchdog has ended the grant
                await asyncio.sleep(0.01)
        assert radio.reads == 1 and ctl.inhibited is None
        radio.key_gate.set()
        with pytest.raises(TxDenied):
            await sending
        assert not entered and not radio.keyed
        assert ctl.inhibited == "ptt_unverified"
        assert not still_reading or not ctl.idle
        radio.readback_gate.set()
        async with asyncio.timeout(2):
            while not ctl.idle:
                await asyncio.sleep(0.01)
        assert radio.reads == 2 and not radio.keyed
        assert ctl.inhibited == "ptt_unverified"  # until recovery

    asyncio.run(go())


def test_each_transmissions_end_is_told_once_after_ptt_was_released() -> None:
    # Decision 0134: a line in the log for each, and none for what was never keyed.
    causes = {**EARLY, "own end": (lambda ctl: None, None)}
    for cause, (end, inhibit) in causes.items():
        radio = Readbacks()
        sim, _, ctl = setup(radio=radio)
        told: list[tuple[int, str | None, bool]] = []

        def ended(
            grant: Grant,
            why: str | None,
            told: list[tuple[int, str | None, bool]] = told,
            radio: SimRadio = radio,
        ) -> None:
            assert grant.keyed_at is not None and grant.ended_at is not None
            told.append((grant.ended_at - grant.keyed_at, why, radio.keyed))
            raise RuntimeError("the disk is full")  # which changes nothing

        ctl.on_ended = ended
        grant = asyncio.run(ctl.request(REQ))
        asyncio.run(grant.__aenter__())
        assert ctl.transmitting and not told
        sim.run(until_ms=sim.now_ms + 70)
        end(ctl)
        asyncio.run(grant.__aexit__(None, None, None))
        why = {"own end": None, "adapter fault": "adapter failed"}.get(cause, inhibit or cause)
        assert told == [(70, why, False)] and not ctl.transmitting
        assert ctl.inhibited == inhibit and ctl.idle
        ctl.radio_fault()
        assert len(told) == 1


def test_an_unkey_command_that_fails_is_told_as_an_early_end() -> None:
    class FailingUnkey(SimRadio):
        async def unkey(self) -> None:
            raise OSError("set_ptt: timeout")

    _, _, ctl = setup(radio=FailingUnkey())
    told: list[str | None] = []
    ctl.on_ended = lambda grant, why: told.append(why)
    grant = asyncio.run(ctl.request(REQ))
    asyncio.run(grant.__aenter__())
    asyncio.run(grant.__aexit__(None, None, None))
    assert told == ["ptt_unverified"]
