# SPDX-License-Identifier: AGPL-3.0-or-later
"""The radio's port on Windows and the relay to rigctld (decision 0153). The relay runs on
any computer, also with Hamlib's real rigctld against an emulated radio. No computer of CI
has a serial port, so on Windows a named pipe stands in for one: it takes the same reads and
writes, but has no lines and no rate."""

from __future__ import annotations

import asyncio
import contextlib
import os
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import pytest

from pyrsos.gateway.radio import windows, windows_port
from pyrsos.gateway.radio.discovery import SerialPort, UsbDevice
from pyrsos.gateway.radio.port import PortAbsent, PortError
from pyrsos.gateway.radio.ptt import RadioPtt
from pyrsos.gateway.radio.rigctld import (
    OwnedRadio,
    RadioAbsent,
    RadioSettings,
    RigctldProcess,
    RigctldSettings,
    check_connection,
    free_port,
)
from pyrsos.gateway.radio.windows_port import ComPort, TcpRelay, com_name
from tests.radio_emulator import TS480, KenwoodRadio
from tests.unit.gateway.test_rigctld import needs_hamlib

on_windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows' own calls")


def run(go: Callable[[], Awaitable[None]]) -> None:
    asyncio.run(asyncio.wait_for(go(), 30))  # type: ignore[arg-type]


async def until(true: Callable[[], object]) -> None:
    for _ in range(500):
        if true():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("it did not happen")


def wait_until(true: Callable[[], object]) -> None:
    asyncio.run(until(true))


# -------------------------------------------------------------- finding it again

USB = UsbDevice("1400-1", "1a86", "7523")


def port(id: str, name: str, com: str) -> SerialPort:
    return SerialPort(id, name, com, USB, None, True)


def test_the_port_is_found_by_its_id_whatever_its_number(monkeypatch: pytest.MonkeyPatch) -> None:
    present = [port(r"USB\A\1", "USB Serial", "COM12"), port(r"USB\A\2", "USB Serial", "COM3")]
    monkeypatch.setattr(windows, "serial_ports", lambda: present)
    assert com_name(r"USB\A\1", "USB Serial") == "COM12"
    assert com_name("com7", None) == "COM7"  # written by hand
    with pytest.raises(PortError, match="2 devices are named"):  # moved, and never a guess
        com_name(r"USB\A\9", "USB Serial")
    present.pop()
    assert com_name(r"USB\A\9", "USB Serial") == "COM12"  # moved to another USB port
    with pytest.raises(PortAbsent, match="not present"):
        com_name(r"USB\A\9", "IC-7300_02038316")


# -------------------------------------------------------------------- the relay


class Stream:
    """A port whose bytes the test sends and reads."""

    def __init__(self) -> None:
        self.written = b""
        self.stopped = 0

    def start(self, on_bytes: Callable[[bytes], None], on_lost: Callable[[str], None]) -> None:
        self.say, self.lose = on_bytes, on_lost

    def write(self, data: bytes) -> None:
        self.written += data

    def stop(self) -> None:
        self.stopped += 1


def from_thread(call: Callable[[], object]) -> None:
    thread = threading.Thread(target=call)
    thread.start()
    thread.join()


def test_the_relay_carries_bytes_both_ways_and_takes_another_rigctld() -> None:
    async def go() -> None:
        radio = Stream()
        relay = TcpRelay(radio)
        host, _, number = relay.start().partition(":")
        assert host == "127.0.0.1"
        for command in (b"FA;", b"IF;"):  # rigctld stops and starts again
            from_thread(lambda: radio.say(b"nobody hears this"))
            reader, writer = await asyncio.open_connection(host, int(number))
            writer.write(command)
            await until(lambda command=command: radio.written.endswith(command))
            from_thread(lambda: radio.say(b"FA00014074000;"))
            assert await reader.readexactly(14) == b"FA00014074000;"
            writer.close()
            await writer.wait_closed()
        # A connection still open does not keep a new one out.
        old, old_writer = await asyncio.open_connection(host, int(number))
        old_writer.write(b"PS;")
        await until(lambda: radio.written.endswith(b"PS;"))
        reader, writer = await asyncio.open_connection(host, int(number))
        assert await old.read() == b""
        writer.write(b"ID;")
        await until(lambda: radio.written.endswith(b"ID;"))
        relay.stop()
        assert await reader.read() == b"" and radio.stopped == 1
        with pytest.raises(OSError):
            await asyncio.open_connection(host, int(number))
        old_writer.close()
        writer.close()

    run(go)


def test_a_port_that_disappears_ends_the_relay_once() -> None:
    lost: list[str] = []

    async def go() -> None:
        radio = Stream()
        relay = TcpRelay(radio, lost.append)
        relay.start()
        from_thread(lambda: (radio.lose("gone"), radio.lose("gone again")))
        await until(lambda: lost)
        await asyncio.sleep(0.05)
        assert lost == ["gone"] and relay.lost == "gone" and radio.stopped == 1
        relay.stop()

    run(go)
    assert lost == ["gone"]


def test_a_relay_stopped_at_once_leaves_nothing() -> None:
    async def go() -> None:
        relay = TcpRelay(Stream())
        number = int(relay.start().partition(":")[2])
        relay.stop()
        await asyncio.sleep(0.05)
        with pytest.raises(OSError):
            await asyncio.open_connection("127.0.0.1", number)
        assert len(asyncio.all_tasks()) == 1

    run(go)


class Terminal(Stream):
    """The emulated radio's pseudo-terminal, read by a thread as a port on Windows is."""

    def __init__(self, path: str) -> None:
        super().__init__()
        import tty

        self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY)
        tty.setraw(self.fd)

    def start(self, on_bytes: Callable[[bytes], None], on_lost: Callable[[str], None]) -> None:
        self.thread = threading.Thread(target=self._read, args=(on_bytes,), daemon=True)
        self.thread.start()

    def _read(self, on_bytes: Callable[[bytes], None]) -> None:
        with contextlib.suppress(OSError):  # the radio's end is closed
            while True:
                on_bytes(os.read(self.fd, 4096))

    def write(self, data: bytes) -> None:
        os.write(self.fd, data)


@pytest.mark.skipif(sys.platform != "linux", reason="the emulated radio needs a pseudo-terminal")
@needs_hamlib
def test_the_real_rigctld_reaches_a_radio_over_tcp() -> None:
    async def go(radio: KenwoodRadio) -> None:
        terminal = Terminal(radio.path)
        relay = TcpRelay(terminal)
        settings = RigctldSettings(TS480, relay.start(), "cat", 38400, free_port())
        process = RigctldProcess(settings)
        client = await process.start()
        try:
            report = await check_connection(client)
            assert report.ok and report.frequency_hz == 14_074_000
            ptt = RadioPtt(client, "cat")
            await ptt.key()
            await until(lambda: radio.transmitting)
            assert not await ptt.released()
            await ptt.unkey()
            assert await ptt.released() and not radio.transmitting
        finally:
            await client.close()
            await process.stop()
            relay.stop()

    with KenwoodRadio() as radio:
        run(lambda: go(radio))


# ------------------------------------------------------------- Windows' own calls


@on_windows
def test_a_port_that_is_not_there_says_so() -> None:
    with pytest.raises(PortAbsent, match="COM250 is not present"):
        ComPort("COM250", 19200).open()
    with pytest.raises(RadioAbsent, match="COM250 is not present"):
        run(OwnedRadio(RadioSettings(TS480, "COM250", "rts", 19200)).start)  # type: ignore[arg-type]


class Library:
    """Windows' calls, with the one that a pipe does not take answered."""

    def __init__(self, real: Any) -> None:
        self.real = real

    def __getattr__(self, name: str) -> Any:
        return getattr(self.real, name)

    def ClearCommError(self, *_: object) -> int:  # noqa: N802
        return 1  # nothing waits: the port then reads byte by byte


@pytest.fixture
def pipe(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Any, ComPort]]:
    """The radio's end of a pipe, and an open port on the other."""
    from multiprocessing import connection

    if sys.platform != "win32":
        pytest.skip("Windows' own calls")
    import _winapi

    name = rf"\\.\pipe\pyrsos-test-{uuid.uuid4()}"
    duplex, byte_wise, one, forever = 3, 0, 1, 0xFFFFFFFF
    radio = _winapi.CreateNamedPipe(
        name, duplex | 0x40000000, byte_wise, one, 4096, 4096, forever, 0
    )
    held = _winapi.CreateFile(name, 0xC0000000, 0, 0, 3, 0x40000000, 0)
    library = Library(windows_port._library())
    monkeypatch.setattr(windows_port, "_library", lambda: library)
    port = ComPort("COM1", 19200)
    port.fd = held
    end = connection.PipeConnection(radio)
    try:
        yield end, port
    finally:
        port.stop()
        _winapi.CloseHandle(held)
        with contextlib.suppress(OSError):
            end.close()


def _put(end: Any, data: bytes) -> None:
    import _winapi

    state, _ = _winapi.WriteFile(end.fileno(), data, overlapped=True)
    state.GetOverlappedResult(True)


def _get(end: Any, size: int) -> bytes:
    import _winapi

    got = b""
    while len(got) < size:
        state, _ = _winapi.ReadFile(end.fileno(), size - len(got), overlapped=True)
        state.GetOverlappedResult(True)
        got += bytes(state.getbuffer())
    return got


@on_windows
def test_the_port_reads_and_writes_at_the_same_time(pipe: tuple[Any, ComPort]) -> None:
    radio, port = pipe
    heard, lost = [], []
    port.start(heard.append, lost.append)
    time.sleep(0.1)  # a read waits already, and must not hold up a write
    port.write(b"FA;")
    port.write(b"IF;")
    assert _get(radio, 6) == b"FA;IF;"
    _put(radio, b"FA00014074000;")
    wait_until(lambda: len(b"".join(heard)) >= 14)
    assert b"".join(heard) == b"FA00014074000;"
    threads = list(port._threads)
    port.stop()  # with a read under way
    assert len(threads) == 2 and not any(t.is_alive() for t in threads) and lost == []


@on_windows
def test_a_port_that_goes_away_is_reported(pipe: tuple[Any, ComPort]) -> None:
    radio, port = pipe
    lost: list[str] = []
    port.start(lambda _: None, lost.append)
    radio.close()
    wait_until(lambda: lost)
    assert len(lost) == 1 and "the radio's port failed" in lost[0]


HOLDER = """
import subprocess, sys, time
from pyrsos.gateway.radio.windows_job import ends_with_this_one

late = "import time; print('up', flush=True); time.sleep(20); print('still here')"
child = subprocess.Popen(
    [sys.executable, "-c", late],
    stdout=sys.stdout,
)
ends_with_this_one(child.pid)
time.sleep(60)
"""


@on_windows
def test_rigctld_ends_when_the_gateway_is_killed() -> None:
    holder = subprocess.Popen([sys.executable, "-c", HOLDER], stdout=subprocess.PIPE)
    assert holder.stdout is not None and holder.stdout.readline().strip() == b"up"
    time.sleep(0.5)  # the job takes the child in meanwhile
    holder.kill()
    holder.wait()
    assert holder.stdout.read() == b""  # the child had this pipe too, and is gone
