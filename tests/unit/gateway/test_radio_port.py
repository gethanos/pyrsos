# SPDX-License-Identifier: AGPL-3.0-or-later
"""The radio's serial port owned by the gateway, and the relay to rigctld (T5.8;
decision 0087). A pseudo-terminal pair stands in for the radio's port: the
gateway opens one end as the port, the other end plays the radio. Pseudo-terminals
have no RTS or DTR, so the lines are a recording stand-in here; the real ones are
checked on a station."""

import asyncio
import contextlib
import errno
import os
import subprocess
import sys
from collections.abc import Callable, Coroutine
from typing import Any

import pytest

from tests.radio_emulator import RecordedLines

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Windows has a port of its own")

if sys.platform != "win32":
    import fcntl
    import termios

    from pyrsos.gateway.radio import port as port_module
    from pyrsos.gateway.radio.port import (
        ModemLines,
        PortAbsent,
        PortError,
        Relay,
        SerialPort,
        hupcl_on,
    )


@pytest.fixture
def radio_end() -> Any:
    """A pseudo-terminal pair: (the radio's end, the path the gateway opens)."""
    master, slave = os.openpty()
    path = os.ttyname(slave)
    yield master, path
    for fd in (master, slave):
        with contextlib.suppress(OSError):
            os.close(fd)


def run(coro: Callable[[], Coroutine[Any, Any, Any]]) -> Any:
    return asyncio.run(coro())


def test_the_lines_go_low_before_anything_else(
    radio_end: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    log: list[str] = []
    real = port_module.configure

    def configure(fd: int, speed: int, hardware_handshake: bool) -> None:
        log.append("configure")
        real(fd, speed, hardware_handshake)

    monkeypatch.setattr(port_module, "configure", configure)
    port = SerialPort(radio_end[1], 19200, lines=RecordedLines(log))
    port.open()
    try:
        assert log == ["lower", "configure"]  # lowered first, then set up
        assert port.read_lines() == (False, False)
    finally:
        port.close()


def test_the_port_is_set_up_with_hupcl_and_its_speed(radio_end: Any) -> None:
    port = SerialPort(radio_end[1], 19200, lines=RecordedLines([]))
    port.open()
    try:
        assert port.fd is not None and hupcl_on(port.fd)
        attrs = termios.tcgetattr(port.fd)
        assert attrs[4] == attrs[5] == termios.B19200
        assert attrs[2] & termios.CSIZE == termios.CS8 and not attrs[2] & termios.PARENB
        assert not attrs[2] & termios.CRTSCTS and not attrs[3] & termios.ECHO
    finally:
        port.close()
    flow = SerialPort(radio_end[1], 38400, hardware_handshake=True, lines=RecordedLines([]))
    flow.open()
    try:
        assert flow.fd is not None and termios.tcgetattr(flow.fd)[2] & termios.CRTSCTS
    finally:
        flow.close()


def test_a_port_that_will_not_keep_hupcl_is_refused(
    radio_end: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(port_module, "hupcl_on", lambda fd: False)
    port = SerialPort(radio_end[1], 19200, lines=RecordedLines([]))
    with pytest.raises(PortError, match="HUPCL did not stay set"):
        port.open()
    assert port.fd is None  # nothing left open


def test_ports_that_cannot_be_opened_or_set_up(radio_end: Any) -> None:
    gone = SerialPort("/dev/pyrsos-no-such-port", 19200)
    with pytest.raises(PortAbsent, match="cannot be opened"):
        gone.open()
    assert not gone.present() and SerialPort(radio_end[1], 19200).present()
    with pytest.raises(PortError, match="speed 12345 is not supported"):
        SerialPort(radio_end[1], 12345, lines=RecordedLines([])).open()
    # A pseudo-terminal has no RTS or DTR: the real line control fails, cleanly.
    with pytest.raises(PortError, match="cannot be set up"):
        SerialPort(radio_end[1], 19200, lines=ModemLines()).open()


def test_lines_are_set_and_read_through_the_owner(radio_end: Any) -> None:
    log: list[str] = []
    port = SerialPort(radio_end[1], 19200, lines=RecordedLines(log))
    port.open()
    port.set_lines(rts=True)
    assert port.read_lines() == (True, False)
    port.set_lines(rts=False)
    assert log == ["lower", "set rts=True dtr=None", "set rts=False dtr=None"]
    port.close()
    with pytest.raises(PortError, match="is not open"):
        port.set_lines(rts=True)


async def read_some(fd: int, want: int, timeout: float = 2.0) -> bytes:
    got = b""
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while len(got) < want and loop.time() < end:
        try:
            got += os.read(fd, 4096)
        except BlockingIOError:
            await asyncio.sleep(0.01)
    return got


def test_the_relay_carries_bytes_both_ways(radio_end: Any) -> None:
    radio, path = radio_end
    os.set_blocking(radio, False)

    async def go() -> None:
        port = SerialPort(path, 19200, lines=RecordedLines([]))
        port.open()
        relay = Relay(port)
        hamlib_path = relay.start()
        hamlib = os.open(hamlib_path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            os.write(hamlib, b"\xfe\xfe\x70\xe0\x03\xfd")  # a CI-V read-frequency frame
            assert await read_some(radio, 6) == b"\xfe\xfe\x70\xe0\x03\xfd"
            os.write(radio, b"FA00014074000;")
            assert await read_some(hamlib, 14) == b"FA00014074000;"
            # rigctld stops and starts again: the relay keeps the terminal open.
            os.close(hamlib)
            hamlib = os.open(hamlib_path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
            os.write(radio, b"ID020;")
            assert await read_some(hamlib, 6) == b"ID020;"
        finally:
            os.close(hamlib)
            relay.stop()
            port.close()

    run(go)


def test_a_port_that_disappears_ends_the_relay_once(radio_end: Any) -> None:
    radio, path = radio_end
    lost: list[str] = []

    async def go() -> None:
        port = SerialPort(path, 19200, lines=RecordedLines([]))
        port.open()
        relay = Relay(port, on_lost=lost.append)
        relay.start()
        os.close(radio)  # the radio's end goes away, as a pulled cable does
        for _ in range(100):
            if lost:
                break
            await asyncio.sleep(0.01)
        relay.stop()
        port.close()

    run(go)
    assert len(lost) == 1 and "port" in lost[0]


def test_a_write_that_fails_after_waiting_is_reported_once() -> None:
    """The buffered path: bytes wait for room, then the far end goes away."""
    errors: list[OSError] = []

    async def go() -> None:
        loop = asyncio.get_running_loop()
        read_end, write_end = os.pipe()
        os.set_blocking(write_end, False)
        pipe = port_module._Pipe(loop, write_end, errors.append)
        try:
            while not pipe.pending:  # fill the pipe until a write has to wait
                pipe.send(b"x" * 65536)
            pipe.send(b"more")  # queued behind what is waiting
            os.close(read_end)  # the device goes away while bytes wait
            for _ in range(100):
                if errors:
                    break
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.05)  # the writer must not fire again
            assert pipe.pending == b""
            assert not loop.remove_writer(write_end)  # no writer left registered
            pipe.send(b"after")  # a failed pipe writes nothing more
        finally:
            os.close(write_end)

    run(go)
    assert len(errors) == 1 and isinstance(errors[0], BrokenPipeError)


def test_a_write_that_fails_at_once_is_reported_once() -> None:
    errors: list[OSError] = []

    async def go() -> None:
        loop = asyncio.get_running_loop()
        read_end, write_end = os.pipe()
        os.close(read_end)
        pipe = port_module._Pipe(loop, write_end, errors.append)
        try:
            pipe.send(b"one")
            pipe.send(b"two")
        finally:
            os.close(write_end)

    run(go)
    assert len(errors) == 1


@pytest.mark.parametrize("first_write", ["fails", "waits then fails"])
def test_a_failed_write_to_the_radio_ends_the_relay_once(
    radio_end: Any, monkeypatch: pytest.MonkeyPatch, first_write: str
) -> None:
    _radio, path = radio_end
    lost: list[str] = []
    real_write = os.write

    async def go() -> None:
        port = SerialPort(path, 19200, lines=RecordedLines([]))
        port.open()
        port_fd = port.fd
        calls = 0

        def write(fd: int, data: Any) -> int:
            nonlocal calls
            if fd != port_fd:
                return real_write(fd, data)
            calls += 1
            if first_write == "waits then fails" and calls == 1:
                raise BlockingIOError
            raise OSError(5, "Input/output error")

        relay = Relay(port, on_lost=lost.append)
        hamlib_path = relay.start()
        hamlib = os.open(hamlib_path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        monkeypatch.setattr(port_module.os, "write", write)
        try:
            real_write(hamlib, b"FA;")
            real_write(hamlib, b"IF;")
            for _ in range(100):
                if lost:
                    break
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.05)
        finally:
            monkeypatch.undo()
            os.close(hamlib)
            relay.stop()
            port.close()

    run(go)
    assert len(lost) == 1 and "radio's port failed" in lost[0]


# ------------------------------------------------------------- the port is the gateway's

TIOCGEXCL = 0x80045440  # Linux: whether a terminal is held for exclusive use


def held_exclusively(fd: int) -> bool:
    if sys.platform == "darwin":  # it has no such question: an opening that fails answers it
        try:
            os.close(os.open(os.ttyname(fd), os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK))
        except OSError as e:
            return e.errno == errno.EBUSY
        return False
    return int.from_bytes(fcntl.ioctl(fd, TIOCGEXCL, b"\0\0\0\0"), sys.byteorder) != 0


def exclusive(path: str) -> bool:
    """Through a descriptor of its own: so only while the port is not exclusive,
    or as root."""
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        return held_exclusively(fd)
    finally:
        os.close(fd)


def hold(path: str) -> subprocess.Popen[str]:
    """Another process with the port open, until killed."""
    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import os, sys, time; os.open(sys.argv[1], os.O_RDWR | os.O_NOCTTY);"
            " print('held', flush=True); time.sleep(30)",
            path,
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
    return holder


def test_a_port_another_process_holds_is_refused_with_its_name(radio_end: Any) -> None:
    path = radio_end[1]
    holder = hold(path)
    try:
        port = SerialPort(path, 19200, lines=RecordedLines([]))
        with pytest.raises(PortError, match=rf"in use by \S+ \(PID {holder.pid}\)"):
            port.open()
        assert port.fd is None  # nothing opened
    finally:
        holder.kill()
        holder.wait()
    port.open()  # once it is gone, the port opens
    port.close()


def test_a_process_that_opened_the_port_before_exclusive_use_is_refused(
    radio_end: Any,
) -> None:
    # Exclusive use keeps out only later openings: a process that opened the port
    # between the first look and TIOCEXCL keeps its descriptor, so the gateway
    # looks again once no other can come, and refuses the port.
    path = radio_end[1]
    holders: list[subprocess.Popen[str]] = []

    class Racing(RecordedLines):
        def lower(self, fd: int) -> None:
            super().lower(fd)
            holders.append(hold(path))  # opens it after the first look

    port = SerialPort(path, 19200, lines=Racing([]))
    try:
        with pytest.raises(PortError) as refused:
            port.open()
        [holder] = holders
        assert "in use by" in str(refused.value) and f"(PID {holder.pid})" in str(refused.value)
        assert port.fd is None
        assert not exclusive(path)  # given up again
    finally:
        for holder in holders:
            holder.kill()
            holder.wait()


def test_no_other_program_opens_the_port_while_the_gateway_holds_it(radio_end: Any) -> None:
    path = radio_end[1]
    port = SerialPort(path, 19200, lines=RecordedLines([]))
    port.open()
    try:
        assert port.fd is not None and held_exclusively(port.fd)
        if os.geteuid() != 0:  # root is not stopped by exclusive use
            with pytest.raises(OSError) as refused:
                os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
            assert refused.value.errno == 16  # EBUSY
    finally:
        port.close()


def test_exclusive_use_ends_with_the_port_and_it_opens_again(
    radio_end: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Recovery and setup's tests close the port and open it again: closing gives
    # up exclusive use, also when an opening fails part way.
    path = radio_end[1]
    port = SerialPort(path, 19200, lines=RecordedLines([]))
    port.open()
    port.close()
    assert not exclusive(path)
    port.open()
    port.close()
    monkeypatch.setattr(port_module, "hupcl_on", lambda fd: False)
    with pytest.raises(PortError, match="HUPCL"):
        port.open()
    assert not exclusive(path)


def test_exclusive_use_comes_after_the_lines_are_lowered(radio_end: Any) -> None:
    # Lowering RTS and DTR stays the first action on the open port (decision 0087).
    calls: list[str] = []

    class Watching(RecordedLines):
        def lower(self, fd: int) -> None:
            calls.append("lower, exclusive=" + str(exclusive(radio_end[1])))
            super().lower(fd)

    port = SerialPort(radio_end[1], 19200, lines=Watching([]))
    port.open()
    port.close()
    assert calls == ["lower, exclusive=False"]
