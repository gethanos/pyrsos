# SPDX-License-Identifier: AGPL-3.0-or-later
"""The radio through rigctld: command line, client, process, connection manager
and connection test (Guide 4.1; decision 0085)."""

import asyncio
import sys
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import pytest

from pyrsos.gateway.radio.hamlib import INSTALL
from pyrsos.gateway.radio.rigctld import (
    RadioLink,
    RigctldClient,
    RigctldError,
    RigctldProcess,
    RigctldSettings,
    check_connection,
    command,
    free_port,
)
from tests.hamlib import needs_hamlib

DEV = "/dev/serial/by-id/usb-R-1-if00"


def args_of(**kw: Any) -> list[str]:
    return command(RigctldSettings(**({"hamlib_model": 3073, "device": DEV, "port": 4600} | kw)))


def test_the_command_line() -> None:
    assert args_of(ptt="rts") == [
        "rigctld",
        "-m",
        "3073",
        "-r",
        DEV,
        "-P",
        "RTS",
        "-T",
        "127.0.0.1",
        "-t",
        "4600",
        "-C",
        "dtr_state=OFF",
    ]


def test_every_line_that_is_not_the_ptt_line_is_held_low() -> None:
    # Linux raises RTS and DTR on open; an interface keyed by RTS would transmit.
    cat = args_of(hamlib_model=3088, ptt="cat", serial_speed=19200)
    assert cat[-6:] == ["-s", "19200", "-C", "dtr_state=OFF", "-C", "rts_state=OFF"]
    assert "-P" in cat and cat[cat.index("-P") + 1] == "RIG"
    dtr = args_of(ptt="dtr")
    assert dtr[-2:] == ["-C", "rts_state=OFF"] and "dtr_state=OFF" not in dtr
    vox = args_of(ptt="vox")
    assert vox[vox.index("-P") + 1] == "NONE" and vox[-4:] == [
        "-C",
        "dtr_state=OFF",
        "-C",
        "rts_state=OFF",
    ]


def test_rts_is_left_to_hardware_handshake() -> None:
    # Hamlib refuses rts_state where RTS is a flow-control line (FT-991, TS-590).
    args = args_of(hamlib_model=1035, ptt="cat", serial_speed=38400, hardware_handshake=True)
    assert "rts_state=OFF" not in args and args[-2:] == ["-C", "dtr_state=OFF"]


def test_a_model_without_a_serial_port_gets_no_serial_settings() -> None:
    args = args_of(hamlib_model=1, ptt="cat", serial_speed=19200, serial=False)
    assert "-C" not in args and "-s" not in args


# ------------------------------------------------------------ a scripted server

Script = Callable[[str], list[str] | None]  # a command line -> answer lines, None: silence


@asynccontextmanager
async def server(script: Script):  # type: ignore[no-untyped-def]
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        while line := await reader.readline():
            answer = script(line.decode().strip())
            if answer is None:
                continue
            writer.write("".join(a + "\n" for a in answer).encode())
            await writer.drain()
        writer.close()

    srv = await asyncio.start_server(handle, "127.0.0.1", 0)
    try:
        yield srv.sockets[0].getsockname()[1]
    finally:
        srv.close()
        await srv.wait_closed()


def radio(
    freq: str | None = "7074000", ptt: str | None = "0", info: str | None = "Example R-1"
) -> Script:
    def answer(line: str) -> list[str] | None:
        name = line.removeprefix("+\\").split()[0]
        if name == "get_freq":
            return ["get_freq:", f"Frequency: {freq}", "RPRT 0"] if freq else ["RPRT -11"]
        if name == "get_mode":
            return ["get_mode:", "Mode: PKTUSB", "Passband: 3000", "RPRT 0"]
        if name == "get_ptt":
            return ["get_ptt:", f"PTT: {ptt}", "RPRT 0"] if ptt is not None else ["RPRT -11"]
        if name == "get_info":
            return ["get_info:", f"Info: {info}", "RPRT 0"] if info is not None else ["RPRT -4"]
        if name == "silent":
            return None
        return ["RPRT -1"]

    return answer


def run(coro: Callable[[], Awaitable[Any]]) -> Any:
    return asyncio.run(coro())


def test_the_client_reads_answers_and_refusals() -> None:
    async def go() -> None:
        async with server(radio()) as port:
            client = await RigctldClient.connect(port)
            assert await client.command("get_mode") == {"Mode": "PKTUSB", "Passband": "3000"}
            with pytest.raises(RigctldError) as e:
                await client.command("set_bogus", "1")
            assert e.value.code == -1 and not client.closed
            await client.close()
            with pytest.raises(RigctldError, match="closed"):
                await client.command("get_freq")

    run(go)


def test_a_command_that_never_answers_closes_the_client() -> None:
    async def go() -> None:
        async with server(radio()) as port:
            client = await RigctldClient.connect(port, timeout_s=0.3)
            with pytest.raises(RigctldError, match="did not answer in time"):
                await client.command("silent")
            assert client.closed  # later answers would be out of step

    run(go)


def test_nothing_listening_is_an_error() -> None:
    async def go() -> None:
        with pytest.raises(RigctldError, match="does not accept connections"):
            await RigctldClient.connect(free_port(), timeout_s=0.5)

    run(go)


def test_the_connection_test_passes_a_radio_that_answers_unkeyed() -> None:
    async def go() -> None:
        async with server(radio()) as port:
            report = await check_connection(await RigctldClient.connect(port))
            assert report.ok and report.problems == ()
            assert (report.frequency_hz, report.mode, report.passband_hz) == (
                7074000,
                "PKTUSB",
                3000,
            )
            assert (report.ptt_keyed, report.info) == (False, "Example R-1")

    run(go)


def test_the_connection_test_fails_on_keyed_or_unreadable_ptt_or_no_frequency() -> None:
    async def go() -> None:
        for script, expected in (
            (radio(ptt="1"), "PTT reads keyed"),
            (radio(ptt=None), "PTT state cannot be read"),
            (radio(freq=None), "does not report its frequency"),
        ):
            async with server(script) as port:
                report = await check_connection(await RigctldClient.connect(port))
                assert not report.ok
                assert any(expected in p for p in report.problems), report.problems
        async with server(radio(info=None)) as port:
            report = await check_connection(await RigctldClient.connect(port))
            assert report.ok and report.info is None  # the description is optional
        async with server(radio(info="None")) as port:  # Hamlib's word for no description
            report = await check_connection(await RigctldClient.connect(port))
            assert report.ok and report.info is None

    run(go)


def test_the_connection_test_sends_only_reads() -> None:
    sent: list[str] = []
    base = radio()

    def record(line: str) -> list[str] | None:
        sent.append(line)
        return base(line)

    async def go() -> None:
        async with server(record) as port:
            await check_connection(await RigctldClient.connect(port))

    run(go)
    assert sent and all(line.startswith("+\\get_") for line in sent), sent


# ------------------------------------------------------------ processes


def test_a_missing_rigctld_says_how_to_install_hamlib() -> None:
    process = RigctldProcess(
        RigctldSettings(1, "/dev/null", "cat", port=free_port(), serial=False),
        program="pyrsos-no-such-rigctld",
    )
    with pytest.raises(RigctldError) as e:
        run(process.start)
    assert INSTALL in str(e.value)


def test_a_rigctld_that_stops_at_once_reports_it() -> None:
    # Python given rigctld's arguments ("-m 1 ...") exits at once on every platform.
    process = RigctldProcess(
        RigctldSettings(1, "/dev/null", "cat", port=free_port(), serial=False),
        program=sys.executable,
    )
    with pytest.raises(RigctldError, match="rigctld stopped"):
        run(process.start)
    assert not process.running


def dummy() -> RigctldProcess:
    """Hamlib's dummy radio, model 1: no hardware, no serial port."""
    return RigctldProcess(
        RigctldSettings(1, "/dev/null", "cat", port=free_port(), serial=False),
        start_timeout_s=10,
    )


@needs_hamlib
def test_the_real_rigctld_with_hamlibs_dummy_radio() -> None:
    async def go() -> None:
        process = dummy()
        client = await process.start()
        try:
            report = await check_connection(client)
            assert report.ok and report.ptt_keyed is False and report.frequency_hz
        finally:
            await client.close()
            await process.stop()
        assert not process.running

    run(go)


@needs_hamlib
def test_the_link_restarts_rigctld_and_reports_health_once_per_change() -> None:
    changes: list[tuple[bool, str | None]] = []

    async def go() -> None:
        link = RadioLink(dummy(), lambda h, r: changes.append((h, r)), 0.1, 0.1, 0.4)
        task = asyncio.create_task(link.run())

        async def until(check: Callable[[], bool]) -> None:
            for _ in range(200):
                if check():
                    return
                await asyncio.sleep(0.05)
            raise AssertionError(changes)

        await until(lambda: changes == [(True, None)])
        process = link.process._process
        assert process is not None
        process.kill()  # rigctld dies: the next check fails
        await until(lambda: len(changes) >= 3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not link.process.running  # stopped on the way out

    run(go)
    assert [h for h, _ in changes[:3]] == [True, False, True]
    assert changes[1][1] is not None
