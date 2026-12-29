# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finding serial ports and sound cards on Windows (Guide 4.1; decision 0152).

Windows keeps every device as a node of a tree, named by its **instance ID**: a serial
port or a sound card hangs below the USB device that it is, and that below the hubs it is
plugged into. The nodes are read through the configuration manager (``cfgmgr32``), which
needs no administrator, and turned here into what ``discovery`` gives on Linux:

- a **serial port** is known by the instance ID of its node. It holds the USB vendor and
  product and the serial number, or, for a device without one, a number that Windows makes
  from the USB port it is in. ``COM5`` is only what the port is called now;
- a **sound card** is known by its position in the USB tree, as on Linux. Windows lists its
  input and its output apart, as endpoints below the card's own node.

The position is read from the **location path**, such as
``PCIROOT(0)#PCI(1400)#USBROOT(0)#USB(3)#USB(1)``: port 1 of the hub on port 3 of a USB
controller, here ``1400-3.1``.

``nodes`` reads; everything after it works on ``Node`` alone, so that it is tested on any
computer.
"""

from __future__ import annotations

import ctypes
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from functools import cache
from typing import Any

from pyrsos.gateway.radio.discovery import SerialPort, SoundCard, UsbDevice

PORTS = "{4d36e978-e325-11ce-bfc1-08002be10318}"  # serial and parallel ports
ENDPOINTS = "{c166523c-fe0c-4a94-a586-f1a80cfbbf3e}"  # one direction of a sound card each

_USB = re.compile(r"USB\\VID_([0-9A-F]{4})&PID_([0-9A-F]{4})(?:&MI_([0-9A-F]{2}))?\\(.+)", re.I)
_BRANCH = re.compile(r"(\w+)\(([^()]*)\)")
_COM = re.compile(r"COM\d+")
_ENDPOINT = re.compile(r"\{0\.0\.([01])\.0{8}\}")  # in an endpoint's name: 0 plays, 1 captures


@dataclass(frozen=True, slots=True)
class Node:
    """A device as Windows lists it."""

    id: str  # the instance ID
    product: str | None = None  # what the USB device calls itself
    name: str | None = None  # what Windows calls it
    location: str | None = None  # the location path
    port: str | None = None  # of a serial port: "COM5"
    parent: Node | None = None


def _above(node: Node) -> Iterator[Node]:
    at: Node | None = node
    while at is not None:
        yield at
        at = at.parent


def position(location: str) -> str | None:
    """The position in the USB tree, in the form ``discovery`` uses: the controller, a dash,
    and the ports from the root hub on, with dots between. None if it is not on USB."""
    controller, ports, on_usb = [], [], False
    for kind, value in _BRANCH.findall(location):
        if kind == "USB":
            ports.append(value)
        elif kind != "USBMI":  # a function of the device, not a place
            on_usb = on_usb or kind == "USBROOT"
            if value != "0" or kind not in ("PCIROOT", "USBROOT"):
                controller.append(value)
    return f"{':'.join(controller)}-{'.'.join(ports)}" if on_usb and ports else None


def usb_of(node: Node) -> tuple[UsbDevice | None, int | None]:
    """The USB device that ``node`` is a part of, and the number of its interface on the way."""
    interface = None
    for at in _above(node):
        if at.id.upper().startswith("BTH"):
            break  # reached by Bluetooth, whose adapter is on USB
        match = _USB.fullmatch(at.id)
        if match is None:
            continue
        vendor, product, function, instance = match.groups()
        if function is not None:  # a function of a device that has several: that one is above
            interface = int(function, 16)
            continue
        # Without a serial number of the device's own, Windows makes one up, with "&" in it.
        serial = None if "&" in instance else instance
        place = None if at.location is None else position(at.location)
        device = UsbDevice(
            place or at.id, vendor.lower(), product.lower(), serial, None, at.product or at.name
        )
        return device, interface
    return None, None


def serial_ports_among(nodes: Iterable[Node]) -> tuple[SerialPort, ...]:
    ports = []
    for node in nodes:
        usb, interface = usb_of(node)
        if usb is None or node.port is None or not _COM.fullmatch(node.port):
            continue
        name = usb.serial or usb.product_name or node.port
        ports.append(SerialPort(node.id, name, node.port, usb, interface, True))
    return tuple(sorted(ports, key=lambda p: int(p.device[3:])))


def sound_cards_among(endpoints: Iterable[Node]) -> tuple[SoundCard, ...]:
    """One card for each USB device, with the directions it has."""
    ways: dict[str, tuple[UsbDevice, set[str]]] = {}
    for node in endpoints:
        usb, _ = usb_of(node)
        way = _ENDPOINT.search(node.id)
        if usb is not None and way is not None:
            ways.setdefault(usb.path, (usb, set()))[1].add(way[1])
    return tuple(
        SoundCard(f"usb-{path}", usb.product_name or path, number, usb, "1" in has, "0" in has)
        for number, (path, (usb, has)) in enumerate(sorted(ways.items()))
    )


# ------------------------------------------------------------------- reading them

_OK, _TOO_SMALL = 0, 0x1A
_PRESENT_OF_CLASS = 0x100 | 0x200
_STRING, _STRINGS = 0x12, 0x2012  # types of a property


class _Key(ctypes.Structure):
    """A property's key: a GUID and a number."""

    _fields_ = [
        ("a", ctypes.c_uint32),
        ("b", ctypes.c_uint16),
        ("c", ctypes.c_uint16),
        ("d", ctypes.c_ubyte * 8),
        ("number", ctypes.c_uint32),
    ]


def _key(guid: str, number: int) -> _Key:
    a, b, c, d, e = guid.split("-")
    return _Key(
        int(a, 16), int(b, 16), int(c, 16), (ctypes.c_ubyte * 8)(*bytes.fromhex(d + e)), number
    )


_PRODUCT = _key("540b947e-8b40-45bc-a8a2-6a0b894cbda2", 4)  # as the device reported it
_NAME = _key("b725f130-47ef-101a-a5f1-02608c9eebac", 10)  # as the Device Manager shows it
_LOCATION = _key("a45c254e-df1c-4efd-8020-67d146a850e0", 37)


@cache
def _library() -> Any:
    lib = ctypes.WinDLL("cfgmgr32")  # type: ignore[attr-defined,unused-ignore]
    text, number, node = ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32
    to_number, to_node = ctypes.POINTER(number), ctypes.POINTER(node)
    arguments: dict[str, list[Any]] = {
        "CM_Get_Device_ID_List_SizeW": [to_number, text, number],
        "CM_Get_Device_ID_ListW": [text, ctypes.c_void_p, number, number],
        "CM_Locate_DevNodeW": [to_node, text, number],
        "CM_Get_Parent": [to_node, node, number],
        "CM_Get_Device_IDW": [node, ctypes.c_void_p, number, number],
        "CM_Get_DevNode_PropertyW": [
            node,
            ctypes.POINTER(_Key),
            to_number,
            ctypes.c_void_p,
            to_number,
            number,
        ],
    }
    for name, kinds in arguments.items():
        function = getattr(lib, name)
        function.restype, function.argtypes = number, kinds
    return lib


def _property(handle: int, key: _Key) -> str | None:
    """A text of the node's, the first of several."""
    lib, kind, size = _library(), ctypes.c_uint32(), ctypes.c_uint32()
    got = lib.CM_Get_DevNode_PropertyW(handle, key, kind, None, size, 0)
    if got != _TOO_SMALL or kind.value not in (_STRING, _STRINGS):
        return None
    room = ctypes.create_string_buffer(size.value)
    if lib.CM_Get_DevNode_PropertyW(handle, key, kind, room, size, 0) != _OK:
        return None
    return room.raw.decode("utf-16-le", errors="replace").split("\0")[0] or None


def _port_of(instance: str) -> str | None:
    import winreg

    where = rf"SYSTEM\CurrentControlSet\Enum\{instance}\Device Parameters"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, where) as key:  # type: ignore[attr-defined,unused-ignore]
            value = winreg.QueryValueEx(key, "PortName")[0]  # type: ignore[attr-defined,unused-ignore]
    except OSError:
        return None
    return value if isinstance(value, str) else None


def _node(handle: int, instance: str) -> Node:
    lib, above, name = _library(), ctypes.c_uint32(), ctypes.create_unicode_buffer(256)
    parent = None
    if (
        lib.CM_Get_Parent(above, handle, 0) == _OK
        and lib.CM_Get_Device_IDW(above, name, len(name), 0) == _OK
    ):
        parent = _node(above.value, name.value)
    return Node(
        instance,
        _property(handle, _PRODUCT),
        _property(handle, _NAME),
        _property(handle, _LOCATION),
        _port_of(instance),
        parent,
    )


def nodes(kind: str) -> list[Node]:
    """The devices of class ``kind`` that are present, each with those above it."""
    lib, size = _library(), ctypes.c_uint32()
    if lib.CM_Get_Device_ID_List_SizeW(size, kind, _PRESENT_OF_CLASS) != _OK or not size.value:
        return []
    room = ctypes.create_unicode_buffer(size.value)
    if lib.CM_Get_Device_ID_ListW(kind, room, size, _PRESENT_OF_CLASS) != _OK:
        return []  # one came or went meanwhile
    found = []
    for instance in filter(None, "".join(room[: size.value]).split("\0")):
        handle = ctypes.c_uint32()
        if lib.CM_Locate_DevNodeW(handle, instance, 0) == _OK:
            found.append(_node(handle.value, instance))
    return found


def endpoints_among(nodes: Iterable[Node], card: str, direction: str) -> list[str]:
    """What Windows' sound calls the devices of ``card`` for "playback" or "capture"."""
    wanted = "0" if direction == "playback" else "1"
    found = []
    for node in nodes:
        usb, _ = usb_of(node)
        way = _ENDPOINT.search(node.id)
        if usb is not None and way is not None and f"usb-{usb.path}" == card and way[1] == wanted:
            found.append(node.id.rpartition("\\")[2])
    return sorted(found)


def endpoints_of(card: str, direction: str) -> list[str]:
    return endpoints_among(nodes(ENDPOINTS), card, direction)


def serial_ports() -> tuple[SerialPort, ...]:
    return serial_ports_among(nodes(PORTS))


def sound_cards() -> tuple[SoundCard, ...]:
    return sound_cards_among(nodes(ENDPOINTS))
