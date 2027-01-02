# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finding the station's serial ports and sound cards and pairing them (Guide 4.1;
decision 0084).

Devices are listed by stable identity, never by names like ``/dev/ttyUSB0``
that change with the order of plugging in. On Linux, and on Windows and macOS as
``windows.py`` and ``mac.py`` say:

- a serial port by its ``/dev/serial/by-id`` link, which udev builds from the USB
  vendor, product, serial number and interface;
- a sound card by its position in the USB tree (``usb-1-2.2``), because the
  sound cards built into radios often carry no serial number, so two radios of
  one model would otherwise look alike.

Each device keeps a name beside its identifier, for the station file's fallback
when the identifier is gone (decision 0052). Only USB devices are listed: a
motherboard serial port or sound card is still usable, written by hand in the
station file.

**Pairing.** A radio with built-in USB is one USB device with serial and audio
interfaces (Icom IC-705), or a small hub inside the radio with a serial bridge and
a sound card beside it (Icom IC-7300). A sound card is paired with a radio's
serial ports when it sits on the same USB device, or, failing that, on the same
hub, not a root hub, with no other serial device claiming it. Pairing only
suggests: a card that two radios could claim is paired with neither, and the
operator confirms.

**Models.** The radio's USB identity suggests profiles (``profiles.suggest``);
the radio then identifies itself through Hamlib and the operator confirms.

On Linux everything is read from ``sysfs`` under a root directory, so tests build a
tree of files and the same code reads it.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from pyrsos.gateway.radio.profiles import RadioProfile, suggest

BY_ID = "/dev/serial/by-id"
_CARD = re.compile(r"^card(\d+)$")


@dataclass(frozen=True, slots=True)
class UsbDevice:
    path: str  # position in the USB tree: "1-2.1" is port 1 of the hub on port 2 of bus 1
    vendor: str  # four lowercase hex digits
    product: str
    serial: str | None = None  # the USB serial number string
    manufacturer: str | None = None
    product_name: str | None = None

    @property
    def hub(self) -> str | None:
        """The position of the hub this device is plugged into, or None for a
        port of a root hub, which every device on the bus shares."""
        return self.path.rsplit(".", 1)[0] if "." in self.path else None


@dataclass(frozen=True, slots=True)
class SerialPort:
    # The /dev/serial/by-id link, or the kernel device when udev made none; on Windows
    # the instance ID, on macOS the device.
    id: str
    name: str  # the USB serial number or product name, for the station file
    device: str  # "/dev/ttyUSB0", "COM5": changes between plug-ins, shown for reference
    usb: UsbDevice
    interface: int | None
    stable: bool  # False when no by-id link exists and id is the kernel device


@dataclass(frozen=True, slots=True)
class SoundCard:
    id: str  # "usb-" and the USB position
    name: str  # the ALSA card ID, such as "CODEC"; elsewhere what the device calls itself
    number: int  # the ALSA card number: changes between plug-ins, shown for reference
    usb: UsbDevice
    capture: bool
    playback: bool


@dataclass(frozen=True, slots=True)
class RadioCandidate:
    usb: UsbDevice  # the device that carries the serial ports
    serial: tuple[SerialPort, ...]  # more than one when the radio has several (IC-705)
    audio: SoundCard | None  # None when no card pairs without doubt
    models: tuple[str, ...]  # suggested profile IDs, best first


@dataclass(frozen=True, slots=True)
class Discovery:
    serial: tuple[SerialPort, ...]
    audio: tuple[SoundCard, ...]
    radios: tuple[RadioCandidate, ...]


def _read(path: Path) -> str | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    return text or None


def _usb_of(start: Path, stop: Path) -> tuple[UsbDevice | None, int | None]:
    """The USB device above a sysfs node, and the interface number on the way."""
    interface = None
    node = start
    while node != stop and node != node.parent:
        if interface is None and (number := _read(node / "bInterfaceNumber")) is not None:
            try:
                interface = int(number, 16)
            except ValueError:
                interface = None
        vendor, product = _read(node / "idVendor"), _read(node / "idProduct")
        if vendor is not None and product is not None:
            device = UsbDevice(
                node.name,
                vendor.lower(),
                product.lower(),
                _read(node / "serial"),
                _read(node / "manufacturer"),
                _read(node / "product"),
            )
            return device, interface
        node = node.parent
    return None, None


def _by_id(root: Path) -> dict[str, str]:
    """Kernel name ("ttyUSB0") -> its /dev/serial/by-id link."""
    folder = root / BY_ID.lstrip("/")
    links: dict[str, str] = {}
    try:
        entries = sorted(folder.iterdir())
    except OSError:
        return links
    for link in entries:
        try:
            target = os.readlink(link)
        except OSError:
            continue
        links[Path(target).name] = f"{BY_ID}/{link.name}"
    return links


def serial_ports(root: Path = Path("/")) -> tuple[SerialPort, ...]:
    """The USB serial ports present, by stable identity."""
    sys_root = root / "sys"
    links = _by_id(root)
    ports = []
    try:
        entries = sorted((sys_root / "class" / "tty").iterdir())
    except OSError:
        return ()
    for entry in entries:
        device_link = entry / "device"
        if not device_link.exists():
            continue  # virtual terminals and pseudo-terminals have no device
        usb, interface = _usb_of(device_link.resolve(), sys_root)
        if usb is None:
            continue
        kernel = entry.name
        link = links.get(kernel)
        name = usb.serial or usb.product_name or kernel
        ports.append(
            SerialPort(link or f"/dev/{kernel}", name, f"/dev/{kernel}", usb, interface, bool(link))
        )
    return tuple(ports)


def sound_cards(root: Path = Path("/")) -> tuple[SoundCard, ...]:
    """The USB sound cards present, by their position in the USB tree."""
    sys_root = root / "sys"
    folder = sys_root / "class" / "sound"
    cards = []
    try:
        entries = sorted(folder.iterdir())
    except OSError:
        return ()
    for entry in entries:
        match = _CARD.match(entry.name)
        if match is None or not (entry / "device").exists():
            continue
        usb, _ = _usb_of((entry / "device").resolve(), sys_root)
        if usb is None:
            continue
        number = int(match.group(1))
        cards.append(
            SoundCard(
                f"usb-{usb.path}",
                _read(entry / "id") or entry.name,
                number,
                usb,
                any(folder.glob(f"pcmC{number}D*c")),
                any(folder.glob(f"pcmC{number}D*p")),
            )
        )
    return tuple(sorted(cards, key=lambda c: c.number))


def cards_present(root: Path = Path("/")) -> tuple[SoundCard, ...]:
    """The sound cards of this computer, whatever system it runs."""
    if sys.platform == "win32" and root == Path("/"):
        from pyrsos.gateway.radio import windows

        return windows.sound_cards()
    if sys.platform == "darwin" and root == Path("/"):
        from pyrsos.gateway.radio import mac

        return mac.sound_cards()
    return sound_cards(root)


def pair(
    ports: Iterable[SerialPort],
    cards: Iterable[SoundCard],
    profiles: Mapping[str, RadioProfile],
) -> tuple[RadioCandidate, ...]:
    """Groups serial ports by USB device and pairs each group with the one sound
    card that belongs to it without doubt."""
    groups: dict[str, list[SerialPort]] = {}
    devices: dict[str, UsbDevice] = {}
    for port in ports:
        groups.setdefault(port.usb.path, []).append(port)
        devices[port.usb.path] = port.usb
    cards = list(cards)
    claims: dict[str, list[str]] = {}  # card id -> serial device paths that claim it
    for path, device in devices.items():
        same = [c for c in cards if c.usb.path == path]
        # A card on its own device beside the serial bridge, under the radio's hub;
        # a card on a device that carries serial ports belongs to that device.
        beside = [
            c
            for c in cards
            if device.hub is not None and c.usb.hub == device.hub and c.usb.path not in devices
        ]
        found = same if same else beside
        if len(found) == 1:
            claims.setdefault(found[0].id, []).append(path)
    paired = {paths[0]: card_id for card_id, paths in claims.items() if len(paths) == 1}
    by_id = {c.id: c for c in cards}
    radios = []
    for path in sorted(groups):
        device = devices[path]
        card_id = paired.get(path)
        group = sorted(groups[path], key=lambda p: (p.interface is None, p.interface, p.id))
        radios.append(
            RadioCandidate(
                device,
                tuple(group),
                None if card_id is None else by_id[card_id],
                suggest(profiles.values(), device.vendor, device.product, device.serial),
            )
        )
    return tuple(radios)


def supported() -> bool:
    """Whether ``discover`` can find anything on this system."""
    return sys.platform in ("linux", "win32", "darwin")


def discover(profiles: Mapping[str, RadioProfile], root: Path = Path("/")) -> Discovery:
    """Every USB serial port and sound card present, and the radios they make."""
    if sys.platform == "win32":
        from pyrsos.gateway.radio import windows

        ports = windows.serial_ports()
    elif sys.platform == "darwin" and root == Path("/"):
        from pyrsos.gateway.radio import mac

        ports = mac.serial_ports()
    else:
        ports = serial_ports(root)
    cards = cards_present(root)
    return Discovery(ports, cards, pair(ports, cards, profiles))


__all__ = [
    "BY_ID",
    "Discovery",
    "RadioCandidate",
    "SerialPort",
    "SoundCard",
    "UsbDevice",
    "discover",
    "pair",
    "serial_ports",
    "sound_cards",
    "supported",
]
