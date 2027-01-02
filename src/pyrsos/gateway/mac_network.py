# SPDX-License-Identifier: AGPL-3.0-or-later
"""This computer's network interfaces on macOS (decision 0184)."""

from __future__ import annotations

import ctypes
import socket
from collections.abc import Iterator
from functools import cache
from typing import Any

_UP, _POINT_TO_POINT = 0x1, 0x10
# macOS' own links to phones and other Macs, and bridges for virtual machines.
NOT_A_NETWORK = ("bridge", "vmenet", "awdl", "llw", "anpi", "ap")


class Address(ctypes.Structure):
    """A sockaddr_in."""

    _fields_ = [
        ("size", ctypes.c_uint8),
        ("family", ctypes.c_uint8),
        ("port", ctypes.c_uint16),
        ("address", ctypes.c_ubyte * 4),
    ]


class Interface(ctypes.Structure):
    """The start of an ifaddrs."""


Interface._fields_ = [
    ("next", ctypes.POINTER(Interface)),
    ("name", ctypes.c_char_p),
    ("flags", ctypes.c_uint32),
    ("address", ctypes.POINTER(Address)),
]


@cache
def _system() -> Any:
    lib = ctypes.CDLL(None)
    lib.getifaddrs.argtypes = [ctypes.POINTER(ctypes.POINTER(Interface))]
    lib.freeifaddrs.argtypes, lib.freeifaddrs.restype = [ctypes.POINTER(Interface)], None
    return lib


def addresses(first: Any) -> Iterator[str]:
    """The IPv4 addresses in the list that starts there, of interfaces that lead to a
    network: a VPN's does not lead to the one at home."""
    while first:
        at = first.contents
        name = (at.name or b"").decode(errors="replace").rstrip("0123456789")
        good = at.flags & _UP and not at.flags & _POINT_TO_POINT and name not in NOT_A_NETWORK
        if good and at.address and at.address.contents.family == socket.AF_INET:
            yield socket.inet_ntoa(bytes(at.address.contents.address))
        first = at.next


def interfaces() -> list[str]:
    first = ctypes.POINTER(Interface)()
    if _system().getifaddrs(ctypes.byref(first)):
        return []
    try:
        return list(addresses(first))
    finally:
        _system().freeifaddrs(first)


__all__ = ["interfaces"]
