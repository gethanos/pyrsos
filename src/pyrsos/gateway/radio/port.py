# SPDX-License-Identifier: AGPL-3.0-or-later
"""The radio's serial port, owned by the gateway (T5.8; decision 0087).

The gateway is the only process that opens the radio's physical serial port.
Hamlib's ``rigctld`` reaches the radio through a pseudo-terminal, and the
``Relay`` passes bytes between the two, so Hamlib keeps every CAT protocol while
the gateway keeps the port and its lines:

- **Lines low at once.** Opening a port raises RTS and DTR; the gateway lowers
  both as its first action on the open port, before setting it up, which on a
  station measured left at most a relay click where Hamlib's own opening, which
  lowers them only after a pause of about 50 ms, made the radio transmit.
- **The lines drop when the gateway dies.** The port is set with ``HUPCL``, read
  back to confirm it, so the operating system lowers RTS and DTR when it closes
  the port, also when the gateway process ends without warning. Hamlib clears
  ``HUPCL`` on the ports it opens; owning the port is what keeps it.
- **PTT on a line is keyed here**, by the transmit controller, never by Hamlib.
- **No other program opens it.** Before opening, the gateway refuses a port that
  another process already holds and names it; once open, it takes the port for
  exclusive use (``TIOCEXCL``), so a later open by another program fails, until
  the gateway closes it. A process run as root is not stopped by it.

The pseudo-terminal and the line controls are the same on Linux and macOS, where only the
name of a port's holder is asked another way (``mac.py``, decision 0182); on
Windows ``windows_port.py`` does the same with that system's own (decision 0153).
Both are a ``Port`` and a ``PortRelay`` to the rest of the gateway.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import os
import sys
from collections.abc import Callable
from typing import Protocol

if sys.platform != "win32":
    import fcntl
    import termios
    import tty


ABSENT = (errno.ENOENT, errno.ENXIO, errno.ENODEV)


class PortError(Exception):
    """The port cannot be opened, set up or used."""


class PortAbsent(PortError):
    """The port is not there: its device is not connected."""


class Lines(Protocol):
    """A serial port's RTS and DTR lines."""

    def lower(self, fd: int) -> None:
        """Both lines low."""
        ...

    def set(self, fd: int, rts: bool | None = None, dtr: bool | None = None) -> None: ...

    def read(self, fd: int) -> tuple[bool, bool]:
        """(RTS, DTR) as the port's driver holds them."""
        ...


class Port(Protocol):
    """The radio's serial port, owned by the gateway."""

    path: str
    speed: int
    fd: int | None  # None while it is closed

    def present(self) -> bool: ...

    def open(self) -> None:
        """Opens it for the gateway alone, its lines low; raises PortError."""
        ...

    def set_speed(self, speed: int) -> None: ...

    def set_lines(self, rts: bool | None = None, dtr: bool | None = None) -> None: ...

    def read_lines(self) -> tuple[bool, bool]: ...

    def close(self) -> None: ...


class PortRelay(Protocol):
    """Bytes between the port and ``rigctld``."""

    def start(self) -> str:
        """What ``rigctld`` opens in place of the radio's port; raises PortError."""
        ...

    def stop(self) -> None: ...


class ModemLines:
    """RTS and DTR through the port's modem-control ioctls."""

    def lower(self, fd: int) -> None:
        self._change(fd, termios.TIOCMBIC, termios.TIOCM_RTS | termios.TIOCM_DTR)

    def set(self, fd: int, rts: bool | None = None, dtr: bool | None = None) -> None:
        for wanted, bit in ((rts, termios.TIOCM_RTS), (dtr, termios.TIOCM_DTR)):
            if wanted is not None:
                self._change(fd, termios.TIOCMBIS if wanted else termios.TIOCMBIC, bit)

    def read(self, fd: int) -> tuple[bool, bool]:
        raw = fcntl.ioctl(fd, termios.TIOCMGET, b"\0\0\0\0")
        bits = int.from_bytes(raw, sys.byteorder)
        return bool(bits & termios.TIOCM_RTS), bool(bits & termios.TIOCM_DTR)

    @staticmethod
    def _change(fd: int, request: int, bits: int) -> None:
        fcntl.ioctl(fd, request, bits.to_bytes(4, sys.byteorder))


def configure(fd: int, speed: int, hardware_handshake: bool) -> None:
    """Raw 8N1 at ``speed`` with ``HUPCL``, so closing the port lowers RTS and DTR;
    RTS/CTS flow control where the model uses hardware handshake."""
    rate = getattr(termios, f"B{speed}", None)
    if rate is None:
        raise PortError(f"serial speed {speed} is not supported")
    attrs = termios.tcgetattr(fd)
    attrs[0] = 0  # iflag: no input processing
    attrs[1] = 0  # oflag: no output processing
    cflag = attrs[2] & ~(termios.CSIZE | termios.PARENB | termios.CSTOPB | termios.CRTSCTS)
    cflag |= termios.CS8 | termios.CREAD | termios.CLOCAL | termios.HUPCL
    if hardware_handshake:
        cflag |= termios.CRTSCTS
    attrs[2] = cflag
    attrs[3] = 0  # lflag: no echo, no line editing, no signals
    attrs[4] = attrs[5] = rate
    attrs[6][termios.VMIN] = 0
    attrs[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, attrs)


def hupcl_on(fd: int) -> bool:
    return bool(termios.tcgetattr(fd)[2] & termios.HUPCL)


def _release(fd: int) -> None:
    """Gives up exclusive use and closes the descriptor. Exclusive use stays with
    the device while anything else holds it open, so it is given up first."""
    with contextlib.suppress(OSError):  # a device already gone: nothing to give up
        fcntl.ioctl(fd, termios.TIOCNXCL)
    with contextlib.suppress(OSError):
        os.close(fd)


def holder_of(path: str, proc: str = "/proc") -> str | None:
    """Another process that has the device at ``path`` open, as "NAME (PID n)",
    or None. Read from ``/proc``; a process whose descriptors this user may not
    read is not seen, so this names a holder where it can and exclusive use
    (``TIOCEXCL``) is what keeps others out. On macOS its own library says it."""
    if sys.platform == "darwin":
        from pyrsos.gateway.radio import mac

        return mac.holder_of(os.path.realpath(path))
    device = os.path.realpath(path)
    me = str(os.getpid())
    try:
        pids = [p for p in os.listdir(proc) if p.isdigit() and p != me]
    except OSError:
        return None
    for pid in pids:
        try:
            fds = os.listdir(f"{proc}/{pid}/fd")
        except OSError:  # gone, or not this user's to read
            continue
        for fd in fds:
            try:
                if os.readlink(f"{proc}/{pid}/fd/{fd}") != device:
                    continue
            except OSError:
                continue
            try:
                with open(f"{proc}/{pid}/comm", encoding="utf-8") as f:
                    name = f.read().strip()
            except OSError:
                name = "a process"
            return f"{name} (PID {pid})"
    return None


class SerialPort:
    """The radio's physical serial port, as the gateway holds it."""

    def __init__(
        self,
        path: str,
        speed: int,
        hardware_handshake: bool = False,
        lines: Lines | None = None,
    ) -> None:
        self.path = path
        self.speed = speed
        self.hardware_handshake = hardware_handshake
        self.lines: Lines = lines if lines is not None else ModemLines()
        self.fd: int | None = None

    def present(self) -> bool:
        """Whether its device is there, asked without opening it."""
        return os.path.exists(self.path)

    def open(self) -> None:
        """Refuses a port another process holds, opens it, lowers RTS and DTR as
        the first action, takes it for exclusive use, refuses it if another
        process opened it in between, sets it up and confirms ``HUPCL``; raises
        PortError, or PortAbsent when its device is not there, leaving nothing open."""
        holder = holder_of(self.path)
        if holder is not None:
            raise PortError(f"{self.path} is in use by {holder}; close that program first")
        try:
            fd = os.open(self.path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        except OSError as e:
            if e.errno == errno.EBUSY:
                raise PortError(f"{self.path} is held by another program for its own use") from None
            kind = PortAbsent if e.errno in ABSENT else PortError
            raise kind(f"{self.path} cannot be opened: {e.strerror or e}") from None
        try:
            self.lines.lower(fd)  # the kernel raised both lines on open
            fcntl.ioctl(fd, termios.TIOCEXCL)  # no other program opens it now
            # One that opened it since the first look keeps its descriptor: looked
            # for again, now that no other can come.
            holder = holder_of(self.path)
            if holder is not None:
                raise PortError(f"{self.path} is in use by {holder}; close that program first")
            configure(fd, self.speed, self.hardware_handshake)
            if not hupcl_on(fd):
                raise PortError(f"{self.path}: HUPCL did not stay set")
        except (OSError, termios.error) as e:
            _release(fd)
            raise PortError(f"{self.path} cannot be set up: {e}") from None
        except PortError:
            _release(fd)
            raise
        self.fd = fd

    def _fd(self) -> int:
        if self.fd is None:
            raise PortError(f"{self.path} is not open")
        return self.fd

    def set_speed(self, speed: int) -> None:
        """Another rate on the open port, set up as at opening. The port is not
        closed and opened again, so its lines do not move (decision 0094)."""
        try:
            configure(self._fd(), speed, self.hardware_handshake)
        except (OSError, termios.error) as e:
            raise PortError(f"{self.path}: the rate cannot be set: {e}") from None
        self.speed = speed

    def set_lines(self, rts: bool | None = None, dtr: bool | None = None) -> None:
        try:
            self.lines.set(self._fd(), rts, dtr)
        except OSError as e:
            raise PortError(f"{self.path}: the lines cannot be set: {e}") from None

    def read_lines(self) -> tuple[bool, bool]:
        try:
            return self.lines.read(self._fd())
        except OSError as e:
            raise PortError(f"{self.path}: the lines cannot be read: {e}") from None

    def close(self) -> None:
        """Closes the port; with HUPCL the driver lowers RTS and DTR."""
        fd, self.fd = self.fd, None
        if fd is not None:
            _release(fd)


class _Pipe:
    """One direction of the relay: what could not be written yet waits here.

    A write that fails for any reason other than "try again later" goes to
    ``on_error`` once; the pipe then drops what was pending and stops writing.
    """

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        fd: int,
        on_error: Callable[[OSError], None],
    ) -> None:
        self.loop = loop
        self.fd = fd
        self.on_error = on_error
        self.pending = b""
        self.failed = False

    def send(self, data: bytes) -> None:
        if self.failed:
            return
        if self.pending:
            self.pending += data
            return
        try:
            written = os.write(self.fd, data)
        except BlockingIOError:
            written = 0
        except OSError as e:
            self._fail(e)
            return
        if written < len(data):
            self.pending = data[written:]
            self.loop.add_writer(self.fd, self._flush)

    def _flush(self) -> None:
        try:
            written = os.write(self.fd, self.pending)
        except BlockingIOError:
            return
        except OSError as e:
            self._fail(e)
            return
        self.pending = self.pending[written:]
        if not self.pending:
            self.loop.remove_writer(self.fd)

    def _fail(self, error: OSError) -> None:
        if self.failed:
            return
        self.failed = True
        self.pending = b""
        self.loop.remove_writer(self.fd)
        self.on_error(error)

    def close(self) -> None:
        self.loop.remove_writer(self.fd)


class Relay:
    """Bytes between the radio's port and a pseudo-terminal for ``rigctld``.

    The relay holds the pseudo-terminal's far end open itself, so ``rigctld`` can
    be stopped and started again without the relay seeing the terminal close. A
    port that fails or disappears (a pulled cable) ends the relay and is reported
    once through ``on_lost``."""

    def __init__(self, port: SerialPort, on_lost: Callable[[str], None] | None = None) -> None:
        self.port = port
        self.on_lost = on_lost
        self.path: str | None = None
        self.lost: str | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._master: int | None = None
        self._slave: int | None = None
        self._to_radio: _Pipe | None = None
        self._to_hamlib: _Pipe | None = None

    def start(self) -> str:
        """Starts relaying on the running event loop; returns the pseudo-terminal
        path that ``rigctld`` opens in place of the radio's port."""
        fd = self.port._fd()
        loop = asyncio.get_running_loop()
        master, slave = os.openpty()
        tty.setraw(slave)
        os.set_blocking(master, False)
        self._loop, self._master, self._slave = loop, master, slave
        self._to_radio = _Pipe(loop, fd, lambda e: self._lose(f"the radio's port failed: {e}"))
        self._to_hamlib = _Pipe(
            loop, master, lambda e: self._lose(f"the relay to rigctld failed: {e}")
        )
        loop.add_reader(fd, self._from_radio)
        loop.add_reader(master, self._from_hamlib)
        self.path = os.ttyname(slave)
        return self.path

    def _from_radio(self) -> None:
        assert self._to_hamlib is not None
        try:
            data = os.read(self.port._fd(), 4096)
        except BlockingIOError:
            return
        except (OSError, PortError) as e:
            self._lose(f"the radio's port failed: {e}")
            return
        if not data:
            self._lose("the radio's port closed (the device may have been unplugged)")
            return
        self._to_hamlib.send(data)

    def _from_hamlib(self) -> None:
        assert self._master is not None and self._to_radio is not None
        try:
            data = os.read(self._master, 4096)
        except (BlockingIOError, OSError):
            return  # nothing to read; the relay's own far end keeps the terminal open
        if data:
            self._to_radio.send(data)

    def _lose(self, reason: str) -> None:
        if self.lost is not None:
            return
        self.lost = reason
        self.stop()
        if self.on_lost is not None:
            self.on_lost(reason)

    def stop(self) -> None:
        """Stops relaying and closes the pseudo-terminal; the port stays as it is."""
        loop = self._loop
        if loop is None:
            return
        self._loop = None
        if self.port.fd is not None:
            loop.remove_reader(self.port.fd)
        for pipe in (self._to_radio, self._to_hamlib):
            if pipe is not None:
                pipe.close()
        for fd in (self._master, self._slave):
            if fd is not None:
                loop.remove_reader(fd)
                os.close(fd)
        self._master = self._slave = None


__all__ = [
    "Lines",
    "ModemLines",
    "Port",
    "PortError",
    "PortRelay",
    "Relay",
    "SerialPort",
    "configure",
    "hupcl_on",
]
