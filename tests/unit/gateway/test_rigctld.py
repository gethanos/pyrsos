# SPDX-License-Identifier: AGPL-3.0-or-later
"""The radio through rigctld: command line, client, process, connection manager
and connection test (Guide 4.1; decision 0085)."""

import asyncio
import os
import sys
import time
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from pyrsos.gateway.radio import rigctld as rigctld_module
from pyrsos.gateway.radio.hamlib import INSTALL
from pyrsos.gateway.radio.ptt import SETTLE_S
from pyrsos.gateway.radio.rigctld import (
    OwnedRadio,
    RadioAbsent,
    RadioSettings,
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
    assert args_of(ptt="rts", serial_speed=19200) == [
        "rigctld",
        "-m",
        "3073",
        "-r",
        DEV,
        "-P",
        "RIG",
        "-T",
        "127.0.0.1",
        "-t",
        "4600",
        "-s",
        "19200",
    ]


def test_no_lines_are_set_and_line_ptt_reads_back_by_cat() -> None:
    # The port's lines belong to the gateway (decision 0087): rigctld sets none,
    # and is told PTT by CAT so its readback asks the radio, for every method but VOX.
    for ptt in ("cat", "rts", "dtr"):
        args = args_of(ptt=ptt)
        assert args[args.index("-P") + 1] == "RIG" and "-C" not in args
    vox = args_of(ptt="vox")
    assert vox[vox.index("-P") + 1] == "NONE" and "-C" not in vox


def test_a_model_without_a_serial_port_gets_no_serial_settings() -> None:
    args = args_of(hamlib_model=1, ptt="cat", serial_speed=19200, serial=False)
    assert "-s" not in args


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


def test_a_cancelled_command_closes_the_client() -> None:
    # Cancelled while its answer was still due: that answer would be read as the
    # next command's, so the client closes (decision 0088).
    async def go() -> None:
        async def late(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                while await reader.readline():
                    await asyncio.sleep(0.3)
                    writer.write(b"get_ptt:\nPTT: 1\nRPRT 0\n")
                    await writer.drain()
            except ConnectionError:
                pass
            finally:
                writer.close()

        srv = await asyncio.start_server(late, "127.0.0.1", 0)
        client = await RigctldClient.connect(srv.sockets[0].getsockname()[1])
        try:
            asking = asyncio.ensure_future(client.command("get_ptt"))
            await asyncio.sleep(0.05)
            asking.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asking
            assert client.closed
            with pytest.raises(RigctldError, match="closed"):
                await client.command("get_ptt")  # never the late answer
        finally:
            await client.close()
            srv.close()
            await srv.wait_closed()

    run(go)


def test_a_slow_answer_is_waited_for() -> None:
    # rigctld can take about four seconds to report a radio that does not answer
    # (Hamlib's one-second tries and three retries); the client must not give up
    # first and leave the connection out of step.
    async def go() -> None:
        async def slow(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                while await reader.readline():
                    await asyncio.sleep(1.5)
                    writer.write(b"get_info:\nInfo: late\nRPRT 0\n")
                    await writer.drain()
            finally:
                # Python 3.12's wait_closed() waits for every connection to close.
                writer.close()

        srv = await asyncio.start_server(slow, "127.0.0.1", 0)
        try:
            client = await RigctldClient.connect(srv.sockets[0].getsockname()[1])
            assert await client.command("get_info") == {"Info": "late"}
            assert not client.closed
            await client.close()
        finally:
            srv.close()
            await srv.wait_closed()

    run(go)


def test_nothing_listening_is_an_error() -> None:
    async def go() -> None:
        with pytest.raises(RigctldError, match="does not accept connections"):
            await RigctldClient.connect(free_port(), connect_timeout_s=0.5)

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


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no process groups like these")
@needs_hamlib
def test_ctrl_c_in_the_terminal_does_not_reach_rigctld() -> None:
    # The terminal sends it to the gateway's process group. rigctld would close its
    # connection, and the radio's PTT by CAT could not be released any more.
    async def go() -> None:
        process = dummy()
        client = await process.start()
        try:
            assert process._process is not None
            assert os.getpgid(process._process.pid) != os.getpgid(0)
        finally:
            await client.close()
            await process.stop()

    run(go)


# ------------------------------------------- the owned port with the real rigctld

not_on_windows = pytest.mark.skipif(sys.platform == "win32", reason="Windows has a port of its own")


@not_on_windows
@needs_hamlib
def test_rigctld_reaches_a_radio_through_the_owned_port() -> None:
    # Hamlib's real rigctld talks to an emulated Kenwood TS-480 through the
    # gateway's port owner and relay; the port's lines are the gateway's.
    from tests.radio_emulator import TS480, KenwoodRadio, RecordedLines

    lines = RecordedLines()

    async def go(radio: KenwoodRadio) -> None:
        owned = OwnedRadio(RadioSettings(TS480, radio.path, "cat", 38400), lines=lines)
        client = await owned.start()
        try:
            report = await check_connection(client)
            assert report.ok and report.frequency_hz == 14_074_000 and report.mode == "USB"
            await client.command("set_ptt", "1")  # CAT PTT goes through Hamlib
            assert radio.transmitting
            # Read back from the radio once no Hamlib cache can answer (decision 0088).
            await asyncio.sleep(SETTLE_S)
            assert (await client.command("get_ptt"))["PTT"] == "1"
            await client.command("set_ptt", "0")
            assert not radio.transmitting
        finally:
            await client.close()
            await owned.stop()
        assert owned.port is None and owned.relay is None and owned.process is None

    with KenwoodRadio() as radio:
        run(lambda: go(radio))
        assert {"ID", "FA"} <= set(radio.heard)
    assert lines.log[0] == "lower"  # the gateway lowered the lines before anything


@not_on_windows
@needs_hamlib
def test_with_line_ptt_rigctld_reads_the_radio_and_never_keys_it() -> None:
    from tests.radio_emulator import TS480, KenwoodRadio, RecordedLines

    async def go(radio: KenwoodRadio) -> None:
        owned = OwnedRadio(RadioSettings(TS480, radio.path, "rts", 38400), lines=RecordedLines())
        client = await owned.start()
        try:
            assert (await check_connection(client)).ok
            radio.transmitting = True  # as when the gateway keys RTS (T5.8)
            await asyncio.sleep(1.0)  # past Hamlib's cache of the PTT state
            assert (await client.command("get_ptt"))["PTT"] == "1"  # read from the radio
        finally:
            await client.close()
            await owned.stop()

    with KenwoodRadio() as radio:
        run(lambda: go(radio))
        assert "TX" not in radio.heard  # Hamlib never keyed it


@not_on_windows
def test_a_port_that_cannot_be_opened_stops_before_rigctld() -> None:
    owned = OwnedRadio(RadioSettings(TS480_MODEL, "/dev/pyrsos-no-such-port", "cat", 19200))
    with pytest.raises(RadioAbsent, match="cannot be opened"):
        run(owned.start)
    assert not owned.present() and owned.process is None and owned.port is None
    with pytest.raises(RigctldError, match="CAT rate is needed"):
        run(OwnedRadio(RadioSettings(TS480_MODEL, "/dev/ttyUSB0", "cat", None)).start)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has a port of its own")
def test_a_cancelled_start_stops_what_it_started(tmp_path: Path) -> None:
    # Cancelled while rigctld is still starting (Ctrl-C at start-up): the port is
    # closed, its lines dropping, and the process ended, not left behind.
    from tests.radio_emulator import TS480, KenwoodRadio, RecordedLines

    never_answers = tmp_path / "rigctld"
    never_answers.write_text("#!/bin/sh\nexec sleep 30\n", encoding="ascii")
    never_answers.chmod(0o755)

    async def go(radio: KenwoodRadio) -> None:
        owned = OwnedRadio(
            RadioSettings(TS480, radio.path, "rts", 38400),
            lines=RecordedLines(),
            program=str(never_answers),
        )
        starting = asyncio.create_task(owned.start())
        for _ in range(100):
            await asyncio.sleep(0.02)
            if owned.process is not None and owned.process.running:
                break
        assert owned.process is not None and owned.port is not None
        process, port = owned.process._process, owned.port
        assert process is not None and port.fd is not None
        starting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await starting
        assert port.fd is None and owned.port is None and owned.relay is None
        assert process.returncode is not None

    with KenwoodRadio() as radio:
        run(lambda: go(radio))


STARTER = """
import asyncio, sys
from pyrsos.gateway.radio import rigctld
from pyrsos.gateway.radio.rigctld import RigctldProcess, RigctldSettings, free_port

rigctld._WATCHED = sys.argv[2] == "True"

async def main() -> None:
    process = RigctldProcess(
        RigctldSettings(1, "/dev/null", "cat", port=free_port(), serial=False),
        program=sys.argv[1],
        start_timeout_s=60,
    )
    starting = asyncio.ensure_future(process.start())
    while process._process is None:
        await asyncio.sleep(0.01)
    print(process._process.pid, flush=True)
    await starting

asyncio.run(main())
"""


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has a job object for it")
@pytest.mark.parametrize("watched", [False, True])
def test_rigctld_ends_when_the_process_that_started_it_is_killed(
    tmp_path: Path, watched: bool
) -> None:
    # The gateway or the PTT test killed with SIGKILL cannot stop rigctld itself: on Linux
    # the kernel ends it (decision 0089, point 10), on macOS the shell that watches it does
    # (0182), which runs on Linux too.
    if not watched and sys.platform != "linux":
        pytest.skip("the parent-death signal is Linux's")
    import subprocess

    from tests.radio_emulator import running

    never_answers = tmp_path / "rigctld"
    never_answers.write_text("#!/bin/sh\necho $$ > $0.pid\nexec sleep 30\n", encoding="ascii")
    never_answers.chmod(0o755)
    starter = subprocess.Popen(
        [sys.executable, "-c", STARTER, str(never_answers), str(watched)],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert starter.stdout is not None
        started = int(starter.stdout.readline())
        said = tmp_path / "rigctld.pid"
        for _ in range(250):
            if said.exists() and said.read_text().strip():
                break
            time.sleep(0.02)
        child = int(said.read_text())
        assert running(child) and (child == started) is not watched
        starter.kill()
        starter.wait()
        for _ in range(100):
            if not running(child):
                break
            time.sleep(0.02)
        assert not running(child)
    finally:
        starter.kill()
        starter.wait()


TS480_MODEL = 2028


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has a job object for it")
def test_what_a_watched_rigctld_says_is_heard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # On macOS a shell stands between the gateway and rigctld (decision 0182).
    monkeypatch.setattr(rigctld_module, "_WATCHED", True)
    fails = tmp_path / "rigctld"
    fails.write_text("#!/bin/sh\necho no such radio >&2\nexit 2\n", encoding="ascii")
    fails.chmod(0o755)
    settings = RigctldSettings(1, "/dev/null", "cat", port=free_port(), serial=False)
    with pytest.raises(RigctldError, match="rigctld stopped: no such radio"):
        run(RigctldProcess(settings, program=str(fails)).start)
    with pytest.raises(RigctldError, match="was not found"):
        run(RigctldProcess(settings, program=str(tmp_path / "missing")).start)


@needs_hamlib
@pytest.mark.skipif(sys.platform == "win32", reason="Windows has a job object for it")
def test_a_watched_rigctld_answers_and_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.radio_emulator import children

    monkeypatch.setattr(rigctld_module, "_WATCHED", True)

    async def go() -> None:
        process = dummy()
        client = await process.start()
        try:
            assert (await check_connection(client)).ok and children("rigctld")
        finally:
            await client.close()
            await process.stop()
        assert not process.running and not children("rigctld")

    run(go)


@needs_hamlib
@pytest.mark.skipif(sys.platform == "win32", reason="Windows has a job object for it")
def test_no_rigctld_is_left_when_its_shell_was_killed(monkeypatch: pytest.MonkeyPatch) -> None:
    # It would hold its TCP port, and the next one could not start.
    from tests.radio_emulator import children, running

    monkeypatch.setattr(rigctld_module, "_WATCHED", True)

    async def go() -> None:
        process = dummy()
        client = await process.start()
        assert process._process is not None
        [pid] = children("rigctld")
        process._process.kill()  # the shell alone
        while process._process.returncode is None:
            await asyncio.sleep(0.01)
        await client.close()
        await process.stop()
        for _ in range(50):
            if not running(pid):
                return
            await asyncio.sleep(0.02)
        raise AssertionError("rigctld is still running")

    run(go)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has a job object for it")
@pytest.mark.parametrize("watched", [False, True])
def test_a_rigctld_that_does_not_end_when_asked_is_ended(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, watched: bool
) -> None:
    # It holds the pipe of its last words, for which the gateway would wait for ever.
    from tests.radio_emulator import running

    monkeypatch.setattr(rigctld_module, "_WATCHED", watched)
    monkeypatch.setattr(rigctld_module, "STOP_S", 0.3)
    deaf = tmp_path / "rigctld"
    deaf.write_text(
        "#!/bin/sh\ntrap '' TERM\necho $$ > $0.pid\nwhile :; do sleep 1; done\n", encoding="ascii"
    )
    deaf.chmod(0o755)
    settings = RigctldSettings(1, "/dev/null", "cat", port=free_port(), serial=False)

    async def go() -> None:
        with pytest.raises(RigctldError, match="did not answer"):
            async with asyncio.timeout(20):
                await RigctldProcess(settings, program=str(deaf), start_timeout_s=1.0).start()

    run(go)
    pid = int((tmp_path / "rigctld.pid").read_text())
    for _ in range(50):
        if not running(pid):
            return
        time.sleep(0.02)
    raise AssertionError("it is still running")
