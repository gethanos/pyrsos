# SPDX-License-Identifier: AGPL-3.0-or-later
"""The radio's serial port on macOS: finding it, and who holds it (Guide 4.1; decision 0182).

macOS keeps its devices in a registry, a tree in which a serial port hangs below the USB
device that it is a part of. ``ioreg``, which every Mac has, writes the USB part of it as a
property list, and ``serial_ports_among`` turns that into what ``discovery`` gives on Linux.

A port is known by its name in ``/dev``, such as ``/dev/cu.usbserial-A10KZP45``: macOS and
the drivers make it from the serial number of the USB device or, for one without, from the
USB port it is in. The ``cu`` name is the one for a program that calls out; opening its twin
``tty`` waits for a carrier that a radio does not give.

The place in the USB tree is read from the location ID, ``0x14230000``: the controller in the
first two digits, then the port of each hub on the way, here ``14-2.3``.

Who holds a port is asked of the system's ``libproc``.
"""

from __future__ import annotations

import ctypes
import os
import plistlib
import subprocess
from collections.abc import Iterable, Mapping
from functools import cache
from pathlib import Path
from typing import Any

from pyrsos.gateway.radio.discovery import SerialPort, UsbDevice

IOREG = ("/usr/sbin/ioreg", "-a", "-l", "-r", "-c", "IOUSBHostDevice")
IOREG_S = 10.0  # how long it may take
CHILDREN = "IORegistryEntryChildren"

Entry = Mapping[str, Any]


def position(location: int) -> str:
    """The place in the USB tree, in the form ``discovery`` uses."""
    ports = []
    for shift in range(20, -1, -4):
        port = location >> shift & 0xF
        if not port:
            break
        ports.append(str(port))
    return f"{location >> 24:x}-{'.'.join(ports) or '0'}"


def _text(entry: Entry, *keys: str) -> str | None:
    for key in keys:
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _usb(entry: Entry) -> UsbDevice | None:
    """The USB device that ``entry`` is; an interface of one has the same numbers."""
    numbers = [entry.get(key) for key in ("idVendor", "idProduct", "locationID")]
    if "bInterfaceNumber" in entry or not all(isinstance(n, int) for n in numbers):
        return None
    vendor, product, location = numbers
    return UsbDevice(
        position(location & 0xFFFF_FFFF),  # type: ignore[operator]
        f"{vendor:04x}",
        f"{product:04x}",
        _text(entry, "USB Serial Number", "kUSBSerialNumberString"),
        _text(entry, "USB Vendor Name", "kUSBVendorString"),
        _text(entry, "USB Product Name", "kUSBProductString"),
    )


def serial_ports_among(devices: Iterable[Entry]) -> tuple[SerialPort, ...]:
    """The serial ports of these USB devices, each once: a device behind a hub is below the
    hub, and may be listed by itself too."""
    found: dict[str, SerialPort] = {}

    def look(entry: Entry, usb: UsbDevice | None, interface: int | None) -> None:
        own = _usb(entry)
        if own is not None:
            usb, interface = own, None
        number = entry.get("bInterfaceNumber")
        if isinstance(number, int):
            interface = number
        path = entry.get("IOCalloutDevice")
        if usb is not None and isinstance(path, str):
            name = usb.serial or usb.product_name or Path(path).name
            found[path] = SerialPort(path, name, path, usb, interface, True)
        for child in entry.get(CHILDREN, ()):
            look(child, usb, interface)

    for device in devices:
        look(device, None, None)
    return tuple(found[path] for path in sorted(found))


def serial_ports() -> tuple[SerialPort, ...]:
    """The USB serial ports of this Mac. Raises OSError if it cannot be asked."""
    try:
        answer = subprocess.run(IOREG, capture_output=True, timeout=IOREG_S, check=True).stdout
        return serial_ports_among(plistlib.loads(answer) if answer.strip() else ())
    except (subprocess.SubprocessError, plistlib.InvalidFileException, ValueError) as e:
        raise OSError(f"the USB devices cannot be read: {e}") from e


_ALL = 1  # PROC_ALL_PIDS
_MOST = 1024  # processes that hold one file


@cache
def _libproc() -> Any:
    lib = ctypes.CDLL(None, use_errno=True)
    number, text, room = ctypes.c_uint32, ctypes.c_char_p, ctypes.c_void_p
    lib.proc_listpidspath.argtypes = [number, number, text, number, room, ctypes.c_int]
    lib.proc_name.argtypes = [ctypes.c_int, room, number]
    return lib


def holder_of(path: str) -> str | None:
    """Another process that has the port open, by either of its names, as "NAME (PID n)", or
    None. One of another user may not be seen."""
    lib, pids = _libproc(), (ctypes.c_int * _MOST)()
    folder, _, name = path.rpartition("/")
    names = [path]
    if name.startswith("cu."):
        names.append(f"{folder}/tty.{name[3:]}")
    for each in names:
        size = lib.proc_listpidspath(_ALL, 0, os.fsencode(each), 0, pids, ctypes.sizeof(pids))
        for pid in pids[: max(0, size) // ctypes.sizeof(ctypes.c_int)]:
            if pid in (0, os.getpid()):
                continue
            called = ctypes.create_string_buffer(256)
            lib.proc_name(pid, called, len(called))
            return f"{called.value.decode(errors='replace') or 'a process'} (PID {pid})"
    return None


__all__ = ["holder_of", "position", "serial_ports", "serial_ports_among"]
