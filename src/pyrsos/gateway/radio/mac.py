# SPDX-License-Identifier: AGPL-3.0-or-later
"""The radio's serial port and sound card on macOS: finding them, and who holds the port
(Guide 4.1; decisions 0182 and 0183).

macOS keeps its devices in a registry, a tree in which a serial port hangs below the USB
device that it is a part of. ``ioreg``, which every Mac has, writes the USB part of it as a
property list, and ``serial_ports_among`` turns that into what ``discovery`` gives on Linux.

A port is known by its name in ``/dev``, such as ``/dev/cu.usbserial-A10KZP45``: macOS and
the drivers make it from the serial number of the USB device or, for one without, from the
USB port it is in. The ``cu`` name is the one for a program that calls out; opening its twin
``tty`` waits for a carrier that a radio does not give.

The place in the USB tree is read from the location ID, ``0x14230000``: the controller in the
first two digits, then the port of each hub on the way, here ``14-2.3``.

A sound card is asked of CoreAudio, which may have one device for what it plays and another
for what it captures. Their UIDs name the USB device by its serial number or, without one,
by its location ID. So a card gets its place in the USB tree, as on Linux. One whose USB
device is not found that way is listed by its UID, and is paired with no radio.

Who holds a port is asked of the system's ``libproc``.
"""

from __future__ import annotations

import ctypes
import os
import plistlib
import re
import subprocess
from collections.abc import Iterable, Mapping, Sequence
from functools import cache
from pathlib import Path
from typing import Any

from pyrsos.gateway.radio.discovery import SerialPort, SoundCard, UsbDevice
from pyrsos.gateway.sound import coreaudio
from pyrsos.gateway.sound.coreaudio import COREAUDIO, AudioDevice
from pyrsos.gateway.sound.stream import SoundError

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


def usb_among(devices: Iterable[Entry]) -> tuple[UsbDevice, ...]:
    """These USB devices and those behind them, each once."""
    found: dict[str, UsbDevice] = {}

    def look(entry: Entry) -> None:
        usb = _usb(entry)
        if usb is not None:
            found[usb.path] = usb
        for child in entry.get(CHILDREN, ()):
            look(child)

    for device in devices:
        look(device)
    return tuple(found.values())


def _usb_of(device: AudioDevice, usb: Sequence[UsbDevice]) -> UsbDevice | None:
    parts = [part.strip() for part in device.uid.split(":")]
    places = {position(int(p, 16)) for p in parts if re.fullmatch(r"[0-9a-fA-F]{7,8}", p)}
    for alike in (
        [u for u in usb if u.serial in parts],
        [u for u in usb if u.path in places],
        [u for u in usb if u.product_name == device.name],
    ):
        if len(alike) == 1:
            return alike[0]
    return None


def _by_card(
    devices: Iterable[AudioDevice], usb: Sequence[UsbDevice]
) -> dict[str, tuple[UsbDevice, list[AudioDevice]]]:
    """The USB sound cards by their ID, each with CoreAudio's devices of it."""
    cards: dict[str, tuple[UsbDevice, list[AudioDevice]]] = {}
    for device in devices:
        if not device.usb:
            continue
        found = _usb_of(device, usb)
        name = COREAUDIO + device.uid if found is None else f"usb-{found.path}"
        # A dot in a place means a hub, and this one has no place.
        found = found or UsbDevice(device.uid.replace(".", "_"), "", "", None, None, device.name)
        cards.setdefault(name, (found, []))[1].append(device)
    return cards


def sound_cards_among(
    devices: Iterable[AudioDevice], usb: Sequence[UsbDevice]
) -> tuple[SoundCard, ...]:
    return tuple(
        SoundCard(
            name,
            found.product_name or parts[0].name,
            number,
            found,
            any(p.capture for p in parts),
            any(p.playback for p in parts),
        )
        for number, (name, (found, parts)) in enumerate(
            sorted(_by_card(devices, usb).items(), key=lambda card: card[0])
        )
    )


def _registry() -> Any:
    """The USB devices of this Mac. Raises OSError if it cannot be asked."""
    try:
        answer = subprocess.run(IOREG, capture_output=True, timeout=IOREG_S, check=True).stdout
        return plistlib.loads(answer) if answer.strip() else ()
    except (subprocess.SubprocessError, plistlib.InvalidFileException, ValueError) as e:
        raise OSError(f"the USB devices cannot be read: {e}") from e


def serial_ports() -> tuple[SerialPort, ...]:
    """The USB serial ports of this Mac. Raises OSError if it cannot be asked."""
    return serial_ports_among(_registry())


@cache
def _seen() -> dict[tuple[AudioDevice, ...], tuple[UsbDevice, ...]]:
    return {}


def _audio() -> tuple[tuple[AudioDevice, ...], tuple[UsbDevice, ...]]:
    """CoreAudio's USB devices and the USB devices there are. ``ioreg`` is a program, and the
    page asks for the card's name again and again: it runs when the devices have changed. One
    that is plugged in again has another number, so that it counts as changed."""
    try:
        devices = tuple(d for d in coreaudio.system().devices() if d.usb)
    except SoundError:
        return (), ()  # no audio service: no card
    seen = _seen()
    if devices and devices not in seen:
        usb = usb_among(_registry())
        if not all(_usb_of(d, usb) for d in devices):
            return devices, usb  # it may not be in the registry yet
        seen.clear()
        seen[devices] = usb
    return devices, seen.get(devices, ())


def sound_cards() -> tuple[SoundCard, ...]:
    """The USB sound cards of this Mac. Raises OSError if it cannot be asked."""
    return sound_cards_among(*_audio())


def endpoints_of(card: str, direction: str) -> list[str]:
    """The UIDs of CoreAudio's devices of the card, for "playback" or "capture"."""
    _, parts = _by_card(*_audio()).get(card, (None, []))
    return [p.uid for p in parts if (p.capture if direction == "capture" else p.playback)]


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
            return process(pid)
    return None


def process(pid: int) -> str:
    """ "NAME (PID n)"."""
    called = ctypes.create_string_buffer(256)
    _libproc().proc_name(pid, called, len(called))
    return f"{called.value.decode(errors='replace') or 'a process'} (PID {pid})"


def card_held_by(uid: str) -> str:
    """The program that has CoreAudio's device for itself."""
    try:
        on = coreaudio.system()
        who = on.holder(on.device(uid, uid))
    except SoundError:
        who = None
    return "another program" if who is None else process(who)


__all__ = [
    "card_held_by",
    "endpoints_of",
    "holder_of",
    "position",
    "process",
    "serial_ports",
    "serial_ports_among",
    "sound_cards",
    "sound_cards_among",
    "usb_among",
]
