# SPDX-License-Identifier: AGPL-3.0-or-later
"""The radio's serial port on Windows, owned by the gateway (decision 0153).

What ``port.py`` does on Linux, with what Windows has:

- **The port** is found by its instance ID (``windows.py``), or by its name when Windows
  has renumbered it and exactly one port has that name (``devices.resolve``).
- **Lines low at once.** The first action on the open port lowers RTS and DTR; its setup
  then tells the driver to hold them low, and they are read back before the port is used.
- **No other program opens it.** Windows opens a serial port for one program only.
- **Closing** lowers both lines first. When the gateway ends without warning, Windows closes
  the port; what the lines do then is the driver's.
- **rigctld reaches the radio over TCP** on the loopback address, since Windows has no
  pseudo-terminals: Hamlib takes ``127.0.0.1:PORT`` in place of a serial port.

Two threads read and write the port, with overlapped calls, so that neither holds up the
other nor the lines; the event loop never waits for the radio.
"""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import queue
import re
import socket
import threading
from collections.abc import Callable
from functools import cache
from typing import Any, Protocol

from pyrsos.gateway.devices import Device, DeviceAbsent, DeviceError, DeviceRef, resolve
from pyrsos.gateway.radio import windows
from pyrsos.gateway.radio.port import Lines, PortAbsent, PortError

LOOPBACK = "127.0.0.1"
READ_MS = 500  # a read without a byte ends after this long, and the port is asked again
WRITE_MS = 2_000  # a radio's port takes a CAT command in far less
STUCK_MS = 5_000  # a read that has not even ended by then never will
STOP_S = 2.0

_COM = re.compile(r"COM\d+", re.I)

_READ_WRITE = 0x8000_0000 | 0x4000_0000
_OPEN_EXISTING, _OVERLAPPED = 3, 0x4000_0000
_INVALID = ctypes.c_void_p(-1).value
_NOT_FOUND, _DENIED, _PENDING = (2, 3), 5, 997
_TIMED_OUT = 1460  # a call that ended by its time-out, which some systems call an error
_SET_RTS, _CLEAR_RTS, _SET_DTR, _CLEAR_DTR = 3, 4, 5, 6
_GET_LINES = 0x1B0078  # IOCTL_SERIAL_GET_DTRRTS: bit 0 is DTR, bit 1 RTS
_PURGE_ALL = 0xF
_BINARY, _WAIT_FOR_CTS, _RTS_HANDSHAKE = 1, 1 << 2, 2 << 12  # in a DCB's flags


class _Dcb(ctypes.Structure):
    """How a port is set up. With neither control bit of RTS or DTR in ``flags``, the
    driver holds that line low."""

    _fields_ = [
        ("size", ctypes.c_uint32),
        ("rate", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("reserved", ctypes.c_uint16),
        ("xon_limit", ctypes.c_uint16),
        ("xoff_limit", ctypes.c_uint16),
        ("bits", ctypes.c_uint8),
        ("parity", ctypes.c_uint8),
        ("stop", ctypes.c_uint8),
        ("xon", ctypes.c_uint8),
        ("xoff", ctypes.c_uint8),
        ("error", ctypes.c_uint8),
        ("eof", ctypes.c_uint8),
        ("event", ctypes.c_uint8),
        ("reserved_too", ctypes.c_uint16),
    ]


class _Queues(ctypes.Structure):
    """COMSTAT: how many bytes wait in the driver."""

    _fields_ = [
        ("flags", ctypes.c_uint32),
        ("received", ctypes.c_uint32),
        ("to_send", ctypes.c_uint32),
    ]


class _Overlapped(ctypes.Structure):
    _fields_ = [
        ("internal", ctypes.c_size_t),
        ("internal_high", ctypes.c_size_t),
        ("offset", ctypes.c_uint64),
        ("event", ctypes.c_void_p),
    ]


@cache
def _library() -> Any:
    lib = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined,unused-ignore]
    handle, number, room = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p
    flag, to_number = ctypes.c_int, ctypes.POINTER(ctypes.c_uint32)
    overlapped = ctypes.POINTER(_Overlapped)
    kinds: dict[str, tuple[Any, list[Any]]] = {
        "CreateFileW": (handle, [ctypes.c_wchar_p, number, number, room, number, number, handle]),
        "CloseHandle": (flag, [handle]),
        "CreateEventW": (handle, [room, flag, flag, ctypes.c_wchar_p]),
        "SetEvent": (flag, [handle]),
        "WaitForMultipleObjects": (number, [number, ctypes.POINTER(handle), flag, number]),
        "ReadFile": (flag, [handle, room, number, to_number, overlapped]),
        "WriteFile": (flag, [handle, room, number, to_number, overlapped]),
        "CancelIoEx": (flag, [handle, overlapped]),
        "GetOverlappedResult": (flag, [handle, overlapped, to_number, flag]),
        "DeviceIoControl": (
            flag,
            [handle, number, room, number, room, number, to_number, overlapped],
        ),
        "GetCommState": (flag, [handle, ctypes.POINTER(_Dcb)]),
        "SetCommState": (flag, [handle, ctypes.POINTER(_Dcb)]),
        "SetCommTimeouts": (flag, [handle, room]),
        "ClearCommError": (flag, [handle, to_number, room]),
        "PurgeComm": (flag, [handle, number]),
        "EscapeCommFunction": (flag, [handle, number]),
    }
    for name, (result, arguments) in kinds.items():
        function = getattr(lib, name)
        function.restype, function.argtypes = result, arguments
    return lib


def _error() -> OSError:
    """What the last call of this thread failed with."""
    code = ctypes.get_last_error()  # type: ignore[attr-defined,unused-ignore]
    failure: OSError = ctypes.WinError(code)  # type: ignore[attr-defined,unused-ignore]
    return failure


def _must(done: int) -> None:
    if not done:
        raise _error()


class _Event:
    """An event that two threads and Windows share."""

    def __init__(self) -> None:
        self.handle: int = _library().CreateEventW(None, True, False, None)
        if not self.handle:
            raise _error()

    def set(self) -> None:
        _library().SetEvent(self.handle)

    def close(self) -> None:
        _library().CloseHandle(self.handle)


class _Call:
    """Overlapped calls on a port, one at a time, given up when ``stop`` is set."""

    def __init__(self, port: int, stop: _Event) -> None:
        self.port = port
        self.stop = stop
        self.done = _Event()

    def finish(self, started: int, state: _Overlapped, wait_ms: int) -> int | None:
        """The bytes the call moved, or None if it was given up; raises OSError. The call
        is over in either case, so its memory is the caller's again."""
        lib, moved = _library(), ctypes.c_uint32()
        if not started:
            error = _error()
            if error.winerror != _PENDING:  # type: ignore[attr-defined,unused-ignore]
                raise error
        both = (ctypes.c_void_p * 2)(self.stop.handle, self.done.handle)
        which = lib.WaitForMultipleObjects(2, both, False, wait_ms)
        if which != 1:
            lib.CancelIoEx(self.port, state)
        ended = lib.GetOverlappedResult(self.port, state, moved, True)
        if which == 0:
            return None
        if which != 1:
            raise OSError("the port's driver does not answer")
        if not ended:
            error = _error()
            if error.winerror != _TIMED_OUT:  # type: ignore[attr-defined,unused-ignore]
                raise error
        return moved.value

    def state(self) -> _Overlapped:
        return _Overlapped(event=self.done.handle)  # the call itself resets the event

    def close(self) -> None:
        self.done.close()


class ComLines:
    """RTS and DTR through the port's driver."""

    def lower(self, fd: int) -> None:
        """Both lines low. A driver that another program left with a handshake on a line
        refuses it; the port's setup, which follows, turns that off and the line low."""
        for change in (_CLEAR_RTS, _CLEAR_DTR):
            _library().EscapeCommFunction(fd, change)

    def set(self, fd: int, rts: bool | None = None, dtr: bool | None = None) -> None:
        for wanted, on, off in ((rts, _SET_RTS, _CLEAR_RTS), (dtr, _SET_DTR, _CLEAR_DTR)):
            if wanted is not None:
                _must(_library().EscapeCommFunction(fd, on if wanted else off))

    def read(self, fd: int) -> tuple[bool, bool]:
        lib, bits, moved, done = _library(), ctypes.c_uint32(), ctypes.c_uint32(), _Event()
        try:
            state = _Overlapped(event=done.handle)
            started = lib.DeviceIoControl(
                fd, _GET_LINES, None, 0, ctypes.byref(bits), ctypes.sizeof(bits), moved, state
            )
            if not started and ctypes.get_last_error() != _PENDING:  # type: ignore[attr-defined,unused-ignore]
                raise _error()
            _must(lib.GetOverlappedResult(fd, state, moved, True))
        finally:
            done.close()
        return bool(bits.value & 2), bool(bits.value & 1)


def configure(handle: int, speed: int, hardware_handshake: bool) -> None:
    """Raw 8N1 at ``speed`` with RTS and DTR held low; RTS/CTS flow control where the model
    uses hardware handshake."""
    lib = _library()
    dcb = _Dcb(size=ctypes.sizeof(_Dcb))
    _must(lib.GetCommState(handle, dcb))
    dcb.rate, dcb.bits, dcb.parity, dcb.stop = speed, 8, 0, 0  # 0: one stop bit
    dcb.flags = _BINARY | (_WAIT_FOR_CTS | _RTS_HANDSHAKE if hardware_handshake else 0)
    dcb.xon, dcb.xoff = 0x11, 0x13
    _must(lib.SetCommState(handle, dcb))
    # A read ends once it has the bytes it asked for, or after READ_MS.
    times = (ctypes.c_uint32 * 5)(0, 0, READ_MS, 0, WRITE_MS)
    _must(lib.SetCommTimeouts(handle, times))


def com_name(path: str, name: str | None) -> str:
    """What the port of the station file is called now, such as "COM5"."""
    if _COM.fullmatch(path):
        return path.upper()  # written by hand
    ports = windows.serial_ports()
    try:
        found = resolve(DeviceRef(path, name), [Device(p.id, p.name) for p in ports])
    except DeviceAbsent as e:
        raise PortAbsent(str(e)) from None
    except DeviceError as e:
        raise PortError(str(e)) from None
    return next(p.device for p in ports if p.id == found.id)


class ComPort:
    """The radio's physical serial port, as the gateway holds it. ``fd`` is Windows' handle."""

    def __init__(
        self,
        path: str,
        speed: int,
        hardware_handshake: bool = False,
        lines: Lines | None = None,
        name: str | None = None,
    ) -> None:
        self.path = path
        self.speed = speed
        self.hardware_handshake = hardware_handshake
        self.lines: Lines = lines if lines is not None else ComLines()
        self.name = name
        self.fd: int | None = None
        self._stop: _Event | None = None
        self._threads: list[threading.Thread] = []
        self._to_write: queue.SimpleQueue[bytes | None] = queue.SimpleQueue()

    def present(self) -> bool:
        """Whether its device is there, asked without opening it."""
        try:
            com_name(self.path, self.name)
        except PortAbsent:
            return False
        except PortError:
            pass  # two with the same name: its opening says so
        return True

    def open(self) -> None:
        """Opens the port for the gateway alone, lowers RTS and DTR as the first action,
        sets it up and reads the lines back; raises PortError, or PortAbsent when its
        device is not there, leaving nothing open."""
        lib = _library()
        com = com_name(self.path, self.name)
        fd = lib.CreateFileW(rf"\\.\{com}", _READ_WRITE, 0, None, _OPEN_EXISTING, _OVERLAPPED, None)
        if fd is None or fd == _INVALID:
            error = _error()
            code = error.winerror  # type: ignore[attr-defined,unused-ignore]
            if code == _DENIED:
                raise PortError(f"{com} is in use by another program; close that program first")
            if code in _NOT_FOUND:
                raise PortAbsent(f"{com} is not present")
            raise PortError(f"{com} cannot be opened: {error.strerror}")
        try:
            self.lines.lower(fd)
            configure(fd, self.speed, self.hardware_handshake)
            rts, dtr = self.lines.read(fd)
            if dtr or (rts and not self.hardware_handshake):
                high = " and ".join(n for n, on in (("RTS", rts), ("DTR", dtr)) if on)
                raise PortError(f"{com}: {high} did not go low")
            _must(lib.PurgeComm(fd, _PURGE_ALL))
        except (OSError, PortError) as e:
            lib.CloseHandle(fd)
            if isinstance(e, PortError):
                raise
            raise PortError(f"{com} cannot be set up: {e.strerror or e}") from None
        self.fd = fd

    def _fd(self) -> int:
        if self.fd is None:
            raise PortError(f"{self.path} is not open")
        return self.fd

    def set_speed(self, speed: int) -> None:
        """Another rate on the open port, set up as at opening. The port is not closed and
        opened again, so its lines stay low (decision 0094)."""
        try:
            configure(self._fd(), speed, self.hardware_handshake)
        except OSError as e:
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

    # ------------------------------------------------------------ its bytes

    def start(self, on_bytes: Callable[[bytes], None], on_lost: Callable[[str], None]) -> None:
        """Reads the port from now on. Both are called from threads of the port's."""
        fd, self._stop = self._fd(), _Event()
        self._to_write = queue.SimpleQueue()
        for work, listener in ((self._reading, on_bytes), (self._writing, None)):
            call = _Call(fd, self._stop)
            thread = threading.Thread(
                target=self._run, args=(work, call, listener, on_lost), daemon=True
            )
            self._threads.append(thread)
            thread.start()

    def write(self, data: bytes) -> None:
        """Sends ``data`` after what waits already; returns at once."""
        self._to_write.put(data)

    @staticmethod
    def _run(
        work: Callable[[_Call, Any], None],
        call: _Call,
        listener: Any,
        on_lost: Callable[[str], None],
    ) -> None:
        try:
            work(call, listener)
        except OSError as e:
            on_lost(f"the radio's port failed: {e.strerror or e}")
        finally:
            call.close()

    @staticmethod
    def _reading(call: _Call, on_bytes: Callable[[bytes], None]) -> None:
        """What waits already, or the first byte to come. Asking what waits also finds a
        device that is gone, whose driver may go on ending reads without a word."""
        lib, room, errors, queues = (
            _library(),
            (ctypes.c_char * 4096)(),
            ctypes.c_uint32(),
            _Queues(),
        )
        while True:
            _must(lib.ClearCommError(call.port, errors, ctypes.byref(queues)))
            size = min(max(queues.received, 1), len(room))
            state = call.state()
            got = call.finish(lib.ReadFile(call.port, room, size, None, state), state, STUCK_MS)
            if got is None:
                return
            if got:
                on_bytes(room.raw[:got])

    def _writing(self, call: _Call, _: None) -> None:
        lib = _library()
        while (data := self._to_write.get()) is not None:
            state = call.state()
            sent = call.finish(
                lib.WriteFile(call.port, data, len(data), None, state), state, STUCK_MS
            )
            if sent is None:
                return
            if sent < len(data):
                raise OSError("it takes no more bytes")

    def stop(self) -> None:
        """Ends reading and writing; the port stays open."""
        stop, self._stop = self._stop, None
        if stop is None:
            return
        stop.set()
        self._to_write.put(None)
        threads, self._threads = self._threads, []
        for thread in threads:
            thread.join(STOP_S)
        if not any(t.is_alive() for t in threads):  # else its driver never answered
            stop.close()

    def close(self) -> None:
        """Lowers RTS and DTR, before anything else, and closes the port."""
        fd, self.fd = self.fd, None
        if fd is not None:
            with contextlib.suppress(OSError):  # a device already gone has no lines
                self.lines.lower(fd)
            self.stop()
            _library().CloseHandle(fd)


class ByteStream(Protocol):
    """A port as the relay needs it."""

    def start(self, on_bytes: Callable[[bytes], None], on_lost: Callable[[str], None]) -> None: ...

    def write(self, data: bytes) -> None: ...

    def stop(self) -> None: ...


class TcpRelay:
    """Bytes between the radio's port and ``rigctld``, over TCP on the loopback address.

    It goes on listening when ``rigctld`` stops, so that another can be started; the newest
    connection is the one served, and what the radio says while there is none is dropped. A
    port that fails or disappears (a pulled cable) ends the relay and is reported once
    through ``on_lost``."""

    def __init__(self, port: ByteStream, on_lost: Callable[[str], None] | None = None) -> None:
        self.port = port
        self.on_lost = on_lost
        self.path: str | None = None
        self.lost: str | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._listening: socket.socket | None = None
        self._accepting: asyncio.Task[None] | None = None
        self._server: asyncio.Server | None = None
        self._hamlib: asyncio.StreamWriter | None = None

    def start(self) -> str:
        """Starts relaying on the running event loop; returns the address that ``rigctld``
        takes in place of the radio's port."""
        loop = asyncio.get_running_loop()
        listening = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            listening.bind((LOOPBACK, 0))
            listening.listen(1)
        except OSError as e:
            listening.close()
            raise PortError(f"the relay to rigctld cannot listen: {e}") from None
        self._loop, self._listening = loop, listening
        self._accepting = loop.create_task(self._serve(listening))
        self.port.start(
            lambda data: self._tell(self._from_radio, data),
            lambda reason: self._tell(self._lose, reason),
        )
        self.path = f"{LOOPBACK}:{listening.getsockname()[1]}"
        return self.path

    def _tell(self, what: Callable[[Any], None], value: object) -> None:
        """From a thread of the port's to the event loop."""
        loop = self._loop
        if loop is not None:
            with contextlib.suppress(RuntimeError):  # the loop has ended meanwhile
                loop.call_soon_threadsafe(what, value)

    async def _serve(self, listening: socket.socket) -> None:
        self._server = await asyncio.start_server(self._from_hamlib, sock=listening)

    async def _from_hamlib(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        before, self._hamlib = self._hamlib, writer
        if before is not None:
            before.close()
        try:
            while self._hamlib is writer and (data := await reader.read(4096)):
                self.port.write(data)
        except OSError:
            pass  # rigctld was ended; the next one connects anew
        finally:
            writer.close()
            if self._hamlib is writer:
                self._hamlib = None

    def _from_radio(self, data: bytes) -> None:
        if self._hamlib is not None:
            self._hamlib.write(data)

    def _lose(self, reason: str) -> None:
        if self.lost is not None or self._loop is None:
            return
        self.lost = reason
        self.stop()
        if self.on_lost is not None:
            self.on_lost(reason)

    def stop(self) -> None:
        """Stops relaying and closes the connection; the port stays open."""
        if self._loop is None:
            return
        self._loop = None
        self.port.stop()
        if self._accepting is not None:
            self._accepting.cancel()
        if self._server is not None:
            self._server.close()
        elif self._listening is not None:
            self._listening.close()
        if self._hamlib is not None:
            self._hamlib.close()


__all__ = ["ByteStream", "ComLines", "ComPort", "TcpRelay", "com_name", "configure"]
