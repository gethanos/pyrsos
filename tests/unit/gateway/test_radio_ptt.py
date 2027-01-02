# SPDX-License-Identifier: AGPL-3.0-or-later
"""The real radio's PTT under the transmit controller (T5.8; decision 0088): keyed
on the gateway's port or by CAT, released at once by the most direct path, and
read back from the radio after a settling period and across a confirmation
window, because Hamlib answers PTT from caches. Hamlib's real rigctld runs
against an emulated Kenwood TS-480 through the gateway's port; the readback
rules are also checked against a scripted client."""

import asyncio
import contextlib
import sys
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from pyrsos.gateway.radio.ptt import RadioPtt
from pyrsos.gateway.radio.rigctld import RigctldError
from tests.hamlib import needs_hamlib

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Windows has a port of its own")


class ScriptedClient:
    """rigctld's PTT answers in order, the last one repeated; records each command."""

    def __init__(self, answers: list[str]) -> None:
        self.answers = answers
        self.sent: list[tuple[str, ...]] = []
        self.times: list[float] = []
        self.closed = False
        self.port: int | None = None
        self.timeout_s = 10.0

    async def command(self, name: str, *args: str) -> dict[str, str]:
        self.sent.append((name, *args))
        if name != "get_ptt":
            return {}
        self.times.append(asyncio.get_running_loop().time())
        value = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return {"PTT": value} if value != "?" else {"Unexpected": "x"}


def run(coro: Callable[[], Awaitable[Any]]) -> Any:
    return asyncio.run(coro())  # type: ignore[arg-type]


def test_ptt_is_read_only_after_settling_then_across_the_confirmation_window() -> None:
    # A read soon after the unkey may come from a cache, either way: none is made
    # while settling; after it every read across the window must say released.
    async def go() -> None:
        client = ScriptedClient(["0"])
        ptt = RadioPtt(client, "cat", settle_s=0.3, confirm_s=0.2, poll_s=0.05)  # type: ignore[arg-type]
        ptt.keyed = True
        start = asyncio.get_running_loop().time()
        assert await ptt.released() and not ptt.keyed
        assert client.times[0] - start >= 0.3  # nothing read while settling
        assert client.times[-1] - start >= 0.5  # the last read ends the window
        assert len(client.times) >= 3

    run(go)


def test_a_keyed_read_anywhere_in_the_window_is_not_released() -> None:
    # A cache a little longer than the settling period says released at first;
    # the radio itself, read later in the window, says keyed.
    async def go() -> None:
        quick = {"settle_s": 0.0, "confirm_s": 0.2, "poll_s": 0.05}
        for answers in (["1"], ["0", "1"], ["0", "0", "1"]):
            ptt = RadioPtt(ScriptedClient(answers), "cat", **quick)  # type: ignore[arg-type]
            ptt.keyed = True
            assert not await ptt.released() and ptt.keyed
        for mode in ("2", "3"):  # transmitting by mic or data PTT counts too
            ptt = RadioPtt(ScriptedClient([mode]), "cat", **quick)  # type: ignore[arg-type]
            assert not await ptt.released()

    run(go)


def test_an_unreadable_answer_is_never_released() -> None:
    async def go() -> None:
        with pytest.raises(RigctldError, match="cannot be read"):
            await RadioPtt(ScriptedClient(["?"]), "cat").released()  # type: ignore[arg-type]

    run(go)


def test_vox_and_a_line_without_its_port_are_refused() -> None:
    client: Any = ScriptedClient(["0"])
    with pytest.raises(ValueError, match="vox cannot be keyed or read back"):
        RadioPtt(client, "vox")
    with pytest.raises(ValueError, match="RTS needs the radio's port"):
        RadioPtt(client, "rts")


def test_a_failed_direct_release_by_cat_is_kept() -> None:
    class Failing(ScriptedClient):
        async def command(self, name: str, *args: str) -> dict[str, str]:
            raise RigctldError("rigctld set_ptt: did not answer in time")

    async def go() -> None:
        ptt = RadioPtt(Failing(["0"]), "cat")  # type: ignore[arg-type]
        ptt.release()
        await asyncio.sleep(0.05)
        assert ptt.release_error is not None and "did not answer" in ptt.release_error

    run(go)


# ------------------------------- PTT by CAT after its connection closed (0088)


class StandIn:
    """rigctld on the loopback address, for the real client: answers ``set_ptt`` and
    ``get_ptt`` for one radio, the key command after ``key_delay_s``, and records
    (connection, command). Like rigctld it reaches the radio one command at a time,
    so a command already sent completes, in order, even if its client has gone."""

    def __init__(self, key_delay_s: float = 0.0) -> None:
        self.key_delay_s = key_delay_s
        self.ptt = 0
        self.heard: list[tuple[int, str]] = []
        self._connections = 0
        self._radio = asyncio.Lock()
        self.server: asyncio.Server | None = None

    async def start(self) -> int:
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        return int(self.server.sockets[0].getsockname()[1])

    async def stop(self) -> None:
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        connection = self._connections
        self._connections += 1
        try:
            while line := await reader.readline():
                command = line.decode().strip().removeprefix("+\\")
                self.heard.append((connection, command))
                name, *args = command.split()
                async with self._radio:
                    if name == "set_ptt":
                        if args == ["1"]:
                            await asyncio.sleep(self.key_delay_s)
                        self.ptt = int(args[0])
                        answer = "set_ptt: " + args[0] + "\nRPRT 0\n"
                    elif name == "get_freq":
                        answer = "get_freq:\nFrequency: 14100000\nRPRT 0\n"
                    else:
                        answer = f"get_ptt:\nPTT: {self.ptt}\nRPRT 0\n"
                with contextlib.suppress(ConnectionError):
                    writer.write(answer.encode())
                    await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()


async def until(check: Callable[[], bool], timeout_s: float = 3.0) -> None:
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout_s
    while not check() and loop.time() < end:
        await asyncio.sleep(0.02)
    assert check()


def test_the_cat_release_after_a_cancelled_key_reaches_rigctld_again() -> None:
    # The key command is cancelled while out: its connection closes, because its
    # answer would be read as the next command's. The direct release must still
    # reach rigctld, on a new connection, and leave the radio unkeyed.
    from pyrsos.gateway.radio.rigctld import RigctldClient

    async def go() -> None:
        rig = StandIn(key_delay_s=0.3)
        client = await RigctldClient.connect(await rig.start())
        try:
            ptt = RadioPtt(client, "cat")
            keying = asyncio.ensure_future(ptt.key())
            await asyncio.sleep(0.05)
            keying.cancel()
            with pytest.raises(asyncio.CancelledError):
                await keying
            assert client.closed
            ptt.release()
            await until(lambda: (1, "set_ptt 0") in rig.heard)  # a new connection
            await until(lambda: rig.ptt == 0 and len(rig.heard) == 2)
            assert rig.heard == [(0, "set_ptt 1"), (1, "set_ptt 0")]
            await asyncio.sleep(0.05)
            assert ptt.release_error is None and not ptt.client.closed
            assert rig.ptt == 0  # the key sent before landed first, then the release
        finally:
            await ptt.client.close()
            await rig.stop()

    run(go)


def test_the_controller_releases_cat_ptt_after_a_cancelled_key() -> None:
    from pyrsos.gateway.clock import SystemClock
    from pyrsos.gateway.radio.rigctld import RigctldClient
    from pyrsos.gateway.txcontrol import DutyCycle, LoopScheduler, TxController, TxPolicy, TxRequest

    async def go() -> None:
        rig = StandIn(key_delay_s=0.3)
        client = await RigctldClient.connect(await rig.start())
        ptt = RadioPtt(client, "cat", settle_s=0.05, confirm_s=0.1, poll_s=0.05)
        try:
            ptt.healthy = True
            clock = SystemClock()
            scheduler = LoopScheduler(clock)
            policy = TxPolicy(
                frozenset({1}), {1: ((14_000_000, 14_350_000),)}, DutyCycle(10_000, 1.0), 0
            )
            ctl = TxController(clock, scheduler, ptt, policy, spawn=scheduler.spawn)
            ctl.adapter_ready()
            ctl.channel_assessed(False, -1_000_000)
            grant = await ctl.request(TxRequest(1, 14_100_000, (300, 2800), 2_000))
            entering = asyncio.ensure_future(grant.__aenter__())
            await asyncio.sleep(0.05)
            entering.cancel()
            with pytest.raises(asyncio.CancelledError):
                await entering
            assert ctl.inhibited == "ptt_unverified"
            await until(lambda: rig.ptt == 0 and (1, "set_ptt 0") in rig.heard)
            await until(lambda: ctl.idle)  # its early end has read PTT back
            assert await ctl.recovered()  # read back over the new connection
        finally:
            await ptt.client.close()
            await rig.stop()

    run(go)


def test_unkey_and_readback_reconnect_but_keying_never_does() -> None:
    from pyrsos.gateway.radio.rigctld import RigctldClient

    async def go() -> None:
        rig = StandIn()
        client = await RigctldClient.connect(await rig.start())
        ptt = RadioPtt(client, "cat", settle_s=0.0, confirm_s=0.0)
        try:
            await client.close()  # as after a timeout
            with pytest.raises(RigctldError, match="closed"):
                await ptt.key()  # a closed connection never leads to a transmission
            assert rig.heard == []
            await ptt.unkey()
            assert rig.heard == [(1, "set_ptt 0")]
            await ptt.client.close()
            assert await ptt.released()
            assert rig.heard[-1] == (2, "get_ptt")
        finally:
            await ptt.client.close()
            await rig.stop()

    run(go)


def test_a_cat_release_with_rigctld_gone_is_recorded() -> None:
    # Nothing in the gateway can unkey a radio keyed by CAT when rigctld itself does
    # not answer: the failure is recorded, and the radio's time-out timer remains.
    from pyrsos.gateway.radio.rigctld import RigctldClient

    async def go() -> None:
        rig = StandIn()
        client = await RigctldClient.connect(await rig.start())
        ptt = RadioPtt(client, "cat")
        await client.close()
        await rig.stop()
        ptt.release()
        await until(lambda: ptt.release_error is not None)
        assert "does not accept connections" in str(ptt.release_error)

    run(go)


# ----------------------------------------- Hamlib's rigctld and an emulated radio


async def owned(radio: Any, ptt: str, lines: Any) -> Any:
    from pyrsos.gateway.radio.rigctld import OwnedRadio, RadioSettings
    from tests.radio_emulator import TS480

    radio_owned = OwnedRadio(RadioSettings(TS480, radio.path, ptt, 38400), lines=lines)
    client = await radio_owned.start()
    return radio_owned, client


@needs_hamlib
def test_hamlibs_ptt_cache_is_off() -> None:
    from tests.radio_emulator import KenwoodRadio, RecordedLines

    async def go(radio: KenwoodRadio) -> None:
        o, client = await owned(radio, "cat", RecordedLines())
        try:
            assert await client.command("get_cache") == {"Timeout (msecs)": "0"}
        finally:
            await client.close()
            await o.stop()

    with KenwoodRadio() as radio:
        run(lambda: go(radio))


@needs_hamlib
def test_cat_ptt_keys_unkeys_and_reads_back() -> None:
    from tests.radio_emulator import KenwoodRadio, RecordedLines

    async def go(radio: KenwoodRadio) -> None:
        o, client = await owned(radio, "cat", RecordedLines())
        try:
            ptt = RadioPtt(client, "cat")
            await ptt.key()
            assert radio.transmitting and ptt.keyed
            await ptt.unkey()
            assert await ptt.released() and not radio.transmitting and not ptt.keyed
            await ptt.key()
            ptt.release()  # the direct path: the unkey command, started at once
            await asyncio.sleep(0.5)
            assert not radio.transmitting
        finally:
            await client.close()
            await o.stop()

    with KenwoodRadio() as radio:
        run(lambda: go(radio))


@needs_hamlib
def test_a_radio_that_stays_keyed_is_found_despite_hamlibs_caches() -> None:
    # The radio ignores the unkey. A readback right after it is answered from a
    # cache; the reads after the settling period reach the radio itself.
    from tests.radio_emulator import KenwoodRadio, RecordedLines

    async def go(radio: KenwoodRadio) -> None:
        o, client = await owned(radio, "cat", RecordedLines())
        try:
            ptt = RadioPtt(client, "cat")  # the real periods
            radio.stuck = True
            await ptt.key()
            await ptt.unkey()
            assert radio.transmitting
            assert not await ptt.released() and ptt.keyed
            radio.stuck = False
            await ptt.unkey()
            # Released now, though a backend cache may still hold the keyed state:
            # the read after the period finds it released.
            assert await ptt.released()
        finally:
            await client.close()
            await o.stop()

    with KenwoodRadio() as radio:
        run(lambda: go(radio))


@needs_hamlib
def test_line_ptt_is_keyed_on_the_port_and_read_back_from_line_and_radio() -> None:
    from tests.radio_emulator import KenwoodRadio, RecordedLines

    class StuckLine(RecordedLines):
        stuck = False

        def set(self, fd: int, rts: bool | None = None, dtr: bool | None = None) -> None:
            if not (self.stuck and rts is False):
                super().set(fd, rts, dtr)

    async def go(radio: KenwoodRadio) -> None:
        lines = StuckLine()
        o, client = await owned(radio, "rts", lines)
        try:
            ptt = RadioPtt(client, "rts", o.port)  # the real periods: longer than the caches
            await ptt.key()
            assert lines.state[0] and not radio.transmitting  # the line, not CAT
            assert "TX" not in radio.heard
            await ptt.unkey()
            assert not lines.state[0] and await ptt.released()
            # The line reads high after the unkey: not released.
            await ptt.key()
            lines.stuck = True
            await ptt.unkey()
            assert not await ptt.released()
            lines.stuck = False
            ptt.release()  # the direct path: both lines low, at once
            assert lines.state == (False, False) and await ptt.released()
            # The line is low but the radio says it transmits: not released.
            radio.transmitting = True
            assert not await ptt.released()
        finally:
            await client.close()
            await o.stop()

    with KenwoodRadio() as radio:
        run(lambda: go(radio))


async def settled(ctl: Any, timeout_s: float = 5.0) -> None:
    """Until the controller's readback after the last transmission is done."""
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout_s
    while ctl._grant is not None and loop.time() < end:
        await asyncio.sleep(0.05)
    assert ctl._grant is None


@needs_hamlib
def test_the_controller_on_a_real_rigctld_ends_cuts_and_inhibits() -> None:
    # The controller over the real radio's PTT: the watchdog ends a transmission
    # at its airtime and PTT reads back released; a radio that stays keyed is
    # inhibited until it reads back released (Guide 4, release paths 1 and 2).
    from pyrsos.gateway.clock import SystemClock
    from pyrsos.gateway.txcontrol import (
        DutyCycle,
        LoopScheduler,
        TxController,
        TxDenied,
        TxPolicy,
        TxRequest,
    )
    from tests.radio_emulator import KenwoodRadio, RecordedLines

    async def go(radio: KenwoodRadio) -> None:
        o, client = await owned(radio, "cat", RecordedLines())
        try:
            ptt = RadioPtt(client, "cat")
            ptt.healthy = True
            clock = SystemClock()
            scheduler = LoopScheduler(clock)
            policy = TxPolicy(
                frozenset({1}), {1: ((14_000_000, 14_350_000),)}, DutyCycle(10_000, 1.0), 0
            )
            ctl = TxController(clock, scheduler, ptt, policy, spawn=scheduler.spawn)
            ctl.adapter_ready()
            ctl.channel_assessed(False, -1_000_000)
            req = TxRequest(1, 14_074_000, (300, 2800), est_airtime_ms=300)
            async with await ctl.request(req) as grant:
                assert radio.transmitting
                await asyncio.sleep(0.6)  # longer than the airtime: the watchdog ends it
                assert grant.cut and not radio.transmitting
            await settled(ctl)
            assert ctl.inhibited is None and not ptt.keyed
            radio.stuck = True
            async with await ctl.request(req):
                pass
            await settled(ctl)
            assert ctl.inhibited == "ptt_stuck"  # the radio still transmits
            with pytest.raises(TxDenied):
                await ctl.request(req)
            assert await ctl.recover() == "ptt_stuck"  # still transmitting
            radio.stuck = False
            radio.transmitting = False  # the operator switched it off and on
            assert not await ctl.recovered()  # held for the operator (decision 0096)
            assert await ctl.recover() == "ok"
        finally:
            await client.close()
            await o.stop()

    with KenwoodRadio() as radio:
        run(lambda: go(radio))


@needs_hamlib
def test_a_tune_on_a_real_rigctld_ends_when_the_radio_ends_it() -> None:
    # The tune sets the dial and starts the radio's tuner by CAT, whatever the PTT
    # method; the radio transmits until its tune ends, and the controller reads
    # PTT back until it does (decision 0090). A tune longer than the key-down
    # limit is an overrun: inhibited until the radio reads back released.
    from pyrsos.gateway.clock import SystemClock
    from pyrsos.gateway.txcontrol import (
        DutyCycle,
        LoopScheduler,
        TxController,
        TxPolicy,
        TxRequest,
    )
    from tests.radio_emulator import KenwoodRadio, RecordedLines

    async def go(radio: KenwoodRadio) -> None:
        lines = RecordedLines()
        o, client = await owned(radio, "rts", lines)
        try:
            # The readback's own timing, past Hamlib's caches (decision 0088): a read
            # sooner after the tune starts gets the cached "released".
            ptt = RadioPtt(client, "rts", o.port)
            ptt.healthy = True
            clock = SystemClock()
            scheduler = LoopScheduler(clock)
            policy = TxPolicy(
                frozenset({1}), {1: ((14_000_000, 14_350_000),)}, DutyCycle(3_500, 1.0), 0
            )
            ctl = TxController(clock, scheduler, ptt, policy, spawn=scheduler.spawn, modem=False)
            req = TxRequest(1, 14_200_000, (-3_000, 3_000), est_airtime_ms=3_500)
            radio.tune_s = 1.5
            assert await (await ctl.request(req)).tune()
            assert radio.tunes == 1 and radio.frequency == "00014200000"
            assert not radio.transmitting and ctl.idle and ctl.inhibited is None
            assert "rts=True" not in " ".join(lines.log)  # the line never keyed the tune
            radio.tune_s = 60.0  # far longer than the 3.5 s limit
            assert not await (await ctl.request(req)).tune()
            assert ctl.inhibited == "tune_overrun" and radio.transmitting
            assert not await ctl.recovered() and ctl.inhibited == "tune_overrun"
            radio.transmitting = False  # the radio ends its tune
            assert await ctl.recovered() and ctl.inhibited is None
        finally:
            await client.close()
            await o.stop()

    with KenwoodRadio() as radio:
        run(lambda: go(radio))


class Dial:
    """rigctld's answers to a tune: set_freq refused with Hamlib's code -9, as the
    G90 does, and the dial then read back as the radio left it."""

    def __init__(self, takes: bool) -> None:
        self.takes = takes
        self.sent: list[tuple[str, ...]] = []
        self.dial = 14_270_000
        self.closed = False

    async def command(self, name: str, *args: str) -> dict[str, str]:
        self.sent.append((name, *args))
        if name == "set_freq":
            if self.takes:
                self.dial = int(args[0])
            raise RigctldError("rigctld set_freq was refused (Hamlib error -9)", -9)
        if name == "get_freq":
            return {"Frequency": str(self.dial)}
        return {}


def test_a_tune_goes_by_the_dial_read_back_not_by_the_radios_answer() -> None:
    # Decision 0090: the G90 refuses set_freq (Hamlib -9) and takes the frequency.
    # The tune goes by the dial read back: on the requested frequency it starts
    # the tuner, and notes what the radio answered; anywhere else it fails without
    # starting it, saying both what the radio answered and what it reads.
    async def go() -> None:
        takes = Dial(takes=True)
        ptt = RadioPtt(takes, "cat")  # type: ignore[arg-type]
        await ptt.dial(14_200_000)
        await ptt.tune()
        set_and_read = [("set_freq", "14200000"), ("get_freq",)]
        assert takes.sent == [("get_freq",), *set_and_read, ("vfo_op", "TUNE")]
        assert ptt.keyed
        assert ptt.tune_note == (
            "rigctld set_freq was refused (Hamlib error -9); the radio reads 14200000 Hz, as asked"
        )
        # On that frequency already, it is only read: the G90 takes up to 1.6 s to refuse.
        takes.sent.clear()
        await ptt.dial(14_200_000)
        assert takes.sent == [("get_freq",)] and ptt.tune_note is None
        stays = Dial(takes=False)
        ptt = RadioPtt(stays, "cat")  # type: ignore[arg-type]
        with pytest.raises(RigctldError) as failed:
            await ptt.dial(14_200_000)
        assert str(failed.value) == (
            "rigctld set_freq was refused (Hamlib error -9); "
            "the radio reads 14270000 Hz, not 14200000 Hz: no tune"
        )
        assert ("vfo_op", "TUNE") not in stays.sent and not ptt.keyed

    run(go)


def test_a_tuner_command_that_the_radio_refuses_is_noted_and_one_without_answer_raises() -> None:
    async def go() -> None:
        code: list[int | None] = [-5]

        class Tuner(Dial):
            async def command(self, name: str, *args: str) -> dict[str, str]:
                if name == "vfo_op":
                    raise RigctldError(f"rigctld {name}: no", code[0])
                return await super().command(name, *args)

        ptt = RadioPtt(Tuner(takes=True), "cat")  # type: ignore[arg-type]
        await ptt.dial(14_200_000)
        assert await ptt.tune() == "rigctld vfo_op: no" and ptt.keyed
        assert ptt.tune_note is not None and ptt.tune_note.endswith("as asked; rigctld vfo_op: no")
        code[0] = None
        with pytest.raises(RigctldError):
            await ptt.tune()

    run(go)


def test_a_tune_whose_frequency_command_gets_no_answer_fails() -> None:
    async def go() -> None:
        class Silent(Dial):
            async def command(self, name: str, *args: str) -> dict[str, str]:
                self.sent.append((name, *args))
                raise RigctldError(f"rigctld {name}: did not answer in time")

        silent = Silent(takes=False)
        ptt = RadioPtt(silent, "cat")  # type: ignore[arg-type]
        with pytest.raises(RigctldError, match="did not answer"):
            await ptt.dial(14_200_000)
        assert silent.sent == [("get_freq",)]

    run(go)
