# SPDX-License-Identifier: AGPL-3.0-or-later
"""This computer's IPv4 addresses on Windows (decision 0155)."""

from __future__ import annotations

import ctypes
import socket
from collections.abc import Iterator

_FLAGS = 0x80 | 0x2 | 0x4 | 0x8  # with the gateways; no anycast, multicast or name servers
_TOO_SMALL = 111
_UP = 1
_LOOPBACK, _TUNNEL = 24, 131  # kinds of interface

_Pointer = ctypes.c_void_p


class _Address(ctypes.Structure):
    """The first part of IP_ADAPTER_UNICAST_ADDRESS."""

    _fields_ = [
        ("length", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("next", _Pointer),
        ("address", _Pointer),
        ("address_length", ctypes.c_int),
    ]


class _Adapter(ctypes.Structure):
    """The first part of IP_ADAPTER_ADDRESSES."""

    _fields_ = [
        ("length", ctypes.c_uint32),
        ("index", ctypes.c_uint32),
        ("next", _Pointer),
        ("name", _Pointer),
        ("unicast", _Pointer),
        ("anycast", _Pointer),
        ("multicast", _Pointer),
        ("name_servers", _Pointer),
        ("suffix", _Pointer),
        ("description", _Pointer),
        ("friendly_name", _Pointer),
        ("physical", ctypes.c_uint8 * 8),
        ("physical_length", ctypes.c_uint32),
        ("flags", ctypes.c_uint32),
        ("mtu", ctypes.c_uint32),
        ("kind", ctypes.c_uint32),
        ("status", ctypes.c_uint32),
        ("index_v6", ctypes.c_uint32),
        ("zones", ctypes.c_uint32 * 16),
        ("prefix", _Pointer),
        ("speeds", ctypes.c_uint64 * 2),
        ("wins", _Pointer),
        ("gateway", _Pointer),
    ]


def _adapters() -> Iterator[tuple[bool, str]]:
    """Whether the interface of each address leads to a router, and the address."""
    ask = ctypes.WinDLL("iphlpapi").GetAdaptersAddresses  # type: ignore[attr-defined,unused-ignore]
    ask.argtypes = [ctypes.c_uint32, ctypes.c_uint32, _Pointer, _Pointer, _Pointer]
    size = ctypes.c_uint32(16_384)
    for _ in range(3):
        room = ctypes.create_string_buffer(size.value)
        got = ask(socket.AF_INET, _FLAGS, None, room, ctypes.byref(size))
        if got != _TOO_SMALL:
            break
    at = ctypes.addressof(room) if got == 0 else None
    while at:
        adapter = _Adapter.from_address(at)
        at = adapter.next
        if adapter.status != _UP or adapter.kind in (_LOOPBACK, _TUNNEL):
            continue
        entry = adapter.unicast
        while entry:
            one = _Address.from_address(entry)
            yield bool(adapter.gateway), socket.inet_ntoa(ctypes.string_at(one.address + 4, 4))
            entry = one.next


def interfaces() -> list[str]:
    """Those that lead to a router, or all when none does. Windows' switches for virtual
    machines lead to none, and no other device reaches them."""
    found = list(_adapters())
    return [a for routed, a in found if routed] or [a for _, a in found]


__all__ = ["interfaces"]
