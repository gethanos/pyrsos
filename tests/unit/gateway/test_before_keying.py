# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the transmit controller looks at again before it keys, on a radio that takes
time (decision 0119)."""

import asyncio
from collections.abc import Callable
from dataclasses import replace

import pytest

from pyrsos.gateway.txcontrol import SimRadio, TxController, TxDenied, TxRequest
from tests.unit.gateway.test_txcontrol import REQ, SlowRadio, loop_controller


class DialRadio(SlowRadio):
    """Its dial is read when ``dial_gate`` opens."""

    def __init__(self) -> None:
        super().__init__()
        self.dial_gate = asyncio.Event()
        self.reads_hz = REQ.dial_hz
        self.dial_raises = False

    async def where(self) -> int | None:
        await self.dial_gate.wait()
        if self.dial_raises:
            raise OSError("get_freq: timeout")
        return await SimRadio.where(self)


def entering(
    during: Callable[[DialRadio, TxController], None],
    sent: bool = False,
    request: TxRequest = REQ,
) -> tuple[DialRadio, TxController, str | None]:
    """A transmission is asked for; ``during`` happens while the dial is read, or
    while the key command is out (``sent``). Returns why it was refused."""

    async def go() -> tuple[DialRadio, TxController, str | None]:
        radio = DialRadio()
        ctl = loop_controller(radio)
        if sent:
            radio.dial_gate.set()
            radio.key_gate.clear()
        reason = None

        async def transmit() -> None:
            nonlocal reason
            try:
                async with await ctl.request(request):
                    pass
            except TxDenied as denied:
                reason = denied.reason

        sending = asyncio.ensure_future(transmit())
        await asyncio.sleep(0.05)
        during(radio, ctl)
        radio.dial_gate.set()
        radio.key_gate.set()
        await sending
        async with asyncio.timeout(2):
            while not ctl.idle:
                await asyncio.sleep(0.01)
        return radio, ctl, reason

    return asyncio.run(go())


def busy(ctl: TxController, after_ms: int | None = None) -> None:
    """The channel is reported busy: now, or as it was ``after_ms`` after the key command
    went out."""
    at_ms = ctl.clock.monotonic_ms()
    if after_ms is not None:
        assert ctl._grant is not None and ctl._grant.keyed_at is not None
        at_ms = ctl._grant.keyed_at + after_ms
    ctl.channel_assessed(True, at_ms)


def test_nothing_happened_meanwhile_and_the_radio_is_keyed() -> None:
    radio, ctl, reason = entering(lambda radio, ctl: None)
    assert reason is None and radio.keyed_count == 1 and ctl.inhibited is None


def test_a_channel_that_became_busy_is_not_keyed_on() -> None:
    radio, ctl, reason = entering(lambda radio, ctl: busy(ctl))
    assert reason == "channel_busy" and radio.keyed_count == 0
    assert ctl.inhibited is None  # it passes by itself


def test_a_channel_busy_before_the_key_command_ends_the_grant_without_sound() -> None:
    radio, ctl, reason = entering(lambda radio, ctl: busy(ctl, after_ms=0), sent=True)
    assert reason == "channel_busy" and radio.keyed_count == 1 and not radio.keyed
    assert ctl.inhibited is None and any("cut channel busy" in w for _, w in ctl.log)


def test_what_is_heard_after_the_key_command_does_not_count() -> None:
    # A radio that goes over to transmit changes what is heard.
    radio, _, reason = entering(lambda radio, ctl: busy(ctl, after_ms=1), sent=True)
    assert reason is None and radio.keyed_count == 1


def test_a_moved_dial_is_told_and_nothing_is_keyed_there() -> None:
    # The operator turned it: no fault, and nothing to recover from.
    read: list[int] = []

    def moved(radio: DialRadio, ctl: TxController) -> None:
        radio.reads_hz = REQ.dial_hz + 1_000
        ctl.on_dial = read.append

    radio, ctl, reason = entering(moved)
    assert reason == "dial_moved" and radio.keyed_count == 0
    assert ctl.inhibited is None and ctl.idle and read == [REQ.dial_hz + 1_000]


def test_a_dial_that_cannot_be_read_inhibits() -> None:
    def fails(radio: DialRadio, ctl: TxController) -> None:
        radio.dial_raises = True

    radio, ctl, reason = entering(fails)
    assert reason == "radio_unhealthy" and ctl.inhibited == "ptt_unverified"
    assert radio.keyed_count == 0


@pytest.mark.parametrize(
    ("what", "reason"),
    [
        ("emergency", "inhibited"),
        ("radio", "inhibited"),
        ("adapter", "adapter_unavailable"),
        ("shutdown", "shutting_down"),
    ],
)
def test_a_fault_while_the_dial_is_read_keeps_the_radio_unkeyed(what: str, reason: str) -> None:
    def fault(radio: DialRadio, ctl: TxController) -> None:
        if what == "emergency":
            ctl._drop("emergency_stop")
        elif what == "radio":
            ctl.radio_fault()
        elif what == "adapter":
            ctl.adapter_fault("failed")
        else:
            ctl.shut_down()

    radio, _, why = entering(fault)
    assert why == reason and radio.keyed_count == 0


def test_after_a_shutdown_nothing_is_keyed_whatever_is_recovered() -> None:
    async def go() -> None:
        radio = SlowRadio()
        ctl = loop_controller(radio)
        async with await ctl.request(REQ) as grant:
            ctl.shut_down()
            assert grant.cut and not radio.keyed
        await asyncio.sleep(0.05)
        for _ in range(2):
            with pytest.raises(TxDenied) as denied:
                await ctl.request(REQ)
            assert denied.value.reason == "shutting_down"
            await ctl.emergency_stop()
            assert await ctl.recover() == "ok"

    asyncio.run(go())


def test_a_hold_set_while_the_dial_is_read_keeps_the_radio_unkeyed() -> None:
    # Decision 0130: a pause pressed at the last moment.
    radio, ctl, reason = entering(lambda radio, ctl: ctl.holds.add("pause"))
    assert reason == "held" and radio.keyed_count == 0
    assert ctl.inhibited is None and ctl.idle


def test_a_hold_leaves_a_transmission_being_keyed_to_its_own_end() -> None:
    radio, ctl, reason = entering(lambda radio, ctl: ctl.holds.add("pause"), sent=True)
    assert reason is None and radio.keyed_count == 1
    assert not any("cut" in what for _, what in ctl.log)


def test_what_the_operator_starts_himself_passes_a_hold() -> None:
    async def go() -> None:
        radio = SlowRadio()
        ctl = loop_controller(radio)
        ctl.holds.update({"pause", "tune"})
        with pytest.raises(TxDenied, match="held"):
            await ctl.request(REQ)
        assert await (await ctl.request(replace(REQ, by_hand=True))).tune()
        ctl.holds.discard("tune")
        with pytest.raises(TxDenied, match="held"):
            await ctl.request(REQ)  # each hold counts
        ctl.holds.discard("pause")
        await ctl.request(REQ)

    asyncio.run(go())


@pytest.mark.parametrize("sent", [False, True])
def test_a_busy_channel_does_not_stop_what_is_sent_anyway(sent: bool) -> None:
    # Decision 0130: at the request, while the dial is read, and while the key
    # command is out.
    def hears(radio: DialRadio, ctl: TxController) -> None:
        busy(ctl, after_ms=0 if sent else None)

    radio, ctl, reason = entering(hears, sent, replace(REQ, anyway=True))
    assert reason is None and radio.keyed_count == 1
    assert not any("cut" in what for _, what in ctl.log)


def test_sent_anyway_passes_over_the_detector_and_nothing_else() -> None:
    async def go() -> None:
        radio = SlowRadio()
        ctl = loop_controller(radio)
        anyway = replace(REQ, anyway=True)
        ctl.policy = replace(ctl.policy, listen_ms=300)
        for assessed_busy, refused in ((True, "channel_busy"), (False, "listen")):
            ctl.channel_assessed(assessed_busy, ctl.clock.monotonic_ms())
            with pytest.raises(TxDenied, match=refused):
                await ctl.request(REQ)
            await ctl.request(anyway)
        ctl.channel_assessed(None, None)
        with pytest.raises(TxDenied, match="channel_unknown"):
            await ctl.request(anyway)
        ctl.channel_assessed(True, ctl.clock.monotonic_ms())
        ctl.holds.add("pause")
        with pytest.raises(TxDenied, match="held"):
            await ctl.request(anyway)
        ctl.radio_fault()
        with pytest.raises(TxDenied, match="inhibited"):
            await ctl.request(replace(anyway, by_hand=True))

    asyncio.run(go())
