# SPDX-License-Identifier: AGPL-3.0-or-later
"""Whose program a connection within this computer belongs to, on macOS (decision 0184).

macOS tells a program which connections the processes of its own user have, and nothing of
those of others. So the connection is looked for among the former: if it is not there, it is
somebody else's."""

from __future__ import annotations

import ctypes
import ipaddress
import os
from collections.abc import Iterator
from functools import cache
from typing import Any

# From Apple's sys/proc_info.h. The places are those in a socket_fdinfo, in bytes.
_OF_A_USER, _OPEN_FILES, _SOCKET = 4, 1, 3  # PROC_UID_ONLY, PROC_PIDLISTFDS, ..FDSOCKETINFO
_IS_SOCKET, _IS_TCP, _ESTABLISHED, _V4 = 2, 2, 4, 1
SIZE = 792
KIND, OTHER_PORT, OWN_PORT, FAMILY, OWN_ADDRESS, STATE = 256, 264, 268, 288, 312, 344
_V4_WITHIN = 12  # an IPv4 address is the last 4 of the 16 bytes
_MORE = 64  # processes and files that may have come since they were counted


class _File(ctypes.Structure):
    _fields_ = [("number", ctypes.c_int32), ("kind", ctypes.c_uint32)]


@cache
def _libproc() -> Any:
    lib = ctypes.CDLL(None)
    flag, number, room = ctypes.c_int, ctypes.c_uint32, ctypes.c_void_p
    lib.proc_listpids.argtypes = [number, number, room, flag]
    lib.proc_pidinfo.argtypes = [flag, flag, ctypes.c_uint64, room, flag]
    lib.proc_pidfdinfo.argtypes = [flag, flag, flag, room, flag]
    return lib


def connection(info: bytes) -> tuple[str, int, int] | None:
    """The own address and port of an open TCP connection, and the other end's port."""

    def number(at: int) -> int:
        return int.from_bytes(info[at : at + 4], "little")

    def port(at: int) -> int:
        return int.from_bytes(info[at : at + 2], "big")

    if len(info) < SIZE or number(KIND) != _IS_TCP or number(STATE) != _ESTABLISHED:
        return None
    raw = info[OWN_ADDRESS : OWN_ADDRESS + 16]
    v4 = info[FAMILY] & _V4
    address = ipaddress.ip_address(raw[_V4_WITHIN:] if v4 else raw)
    return str(address), port(OWN_PORT), port(OTHER_PORT)


def _connections() -> Iterator[tuple[str, int, int]]:
    """Those of this user's processes."""
    lib, me = _libproc(), os.getuid()
    size = ctypes.sizeof(ctypes.c_int)
    pids = (ctypes.c_int * (lib.proc_listpids(_OF_A_USER, me, None, 0) // size + _MORE))()
    got = lib.proc_listpids(_OF_A_USER, me, pids, ctypes.sizeof(pids))
    info = ctypes.create_string_buffer(SIZE)
    for pid in filter(None, pids[: max(0, got) // size]):
        count = lib.proc_pidinfo(pid, _OPEN_FILES, 0, None, 0) // ctypes.sizeof(_File) + _MORE
        files = (_File * max(_MORE, count))()
        got = lib.proc_pidinfo(pid, _OPEN_FILES, 0, files, ctypes.sizeof(files))
        for file in files[: max(0, got) // ctypes.sizeof(_File)]:
            if file.kind != _IS_SOCKET:
                continue
            if lib.proc_pidfdinfo(pid, file.number, _SOCKET, info, SIZE) == SIZE and (
                found := connection(info.raw)
            ):
                yield found


def of_this_user(caller: tuple[str, int], server_port: int) -> bool:
    """Whether the connection from ``caller`` to ``server_port`` of this computer belongs to
    a program of the user the gateway runs as."""
    own = ipaddress.ip_address(caller[0])
    mapped = own.ipv4_mapped if isinstance(own, ipaddress.IPv6Address) else None
    return (str(mapped or own), caller[1], server_port) in _connections()


__all__ = ["connection", "of_this_user"]
