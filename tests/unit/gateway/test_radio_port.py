# SPDX-License-Identifier: AGPL-3.0-or-later
"""The radio's serial port owned by the gateway, and the relay to rigctld (T5.8;
decision 0087). A pseudo-terminal pair stands in for the radio's port: the
gateway opens one end as the port, the other end plays the radio. Pseudo-terminals
have no RTS or DTR, so the lines are a recording stand-in here; the real ones are
checked on a station."""

import asyncio
import contextlib
import os
import sys
from collections.abc import Callable, Coroutine
from typing import Any

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="the port owner is Linux only")

if sys.platform == "linux":
    import termios

    from pyrsos.gateway.radio import port as port_module
    from pyrsos.gateway.radio.port import (
        ModemLines,
        PortError,
        Relay,
        SerialPort,
        hupcl_on,
    )


class RecordedLines:
    """RTS and DTR as a list of what was done, in order."""

    def __init__(self, log: list[str]) -> None:
        self.log = log
        self.state = (True, True)  # the kernel raises both when a port opens

    def lower(self, fd: int) -> None:
        self.log.append("lower")
        self.state = (False, False)

    def set(self, fd: int, rts: bool | None = None, dtr: bool | None = None) -> None:
        self.log.append(f"set rts={rts} dtr={dtr}")
        self.state = (self.state[0] if rts is None else rts, self.state[1] if dtr is None else dtr)

    def read(self, fd: int) -> tuple[bool, bool]:
        return self.state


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
    with pytest.raises(PortError, match="cannot be opened"):
        SerialPort("/dev/pyrsos-no-such-port", 19200).open()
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
