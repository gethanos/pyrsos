# SPDX-License-Identifier: AGPL-3.0-or-later
"""Whose program a connection within this computer belongs to, on Windows (decision 0155):
Windows' table of connections names the process, and the process its user."""

from __future__ import annotations

import ctypes
import socket
from functools import cache
from typing import Any

V4_ROW, V6_ROW = 24, 56  # sizes of a row, in bytes
_CONNECTIONS = 4  # TCP_TABLE_OWNER_PID_CONNECTIONS
_ESTABLISHED = 5
_TOO_SMALL = 122
_ASK_A_LITTLE = 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION
_TOKEN_QUERY, _TOKEN_USER = 0x8, 1


@cache
def _library(name: str) -> Any:
    lib = ctypes.WinDLL(name, use_last_error=True)  # type: ignore[attr-defined,unused-ignore]
    handle, number, flag, pointer = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_void_p
    kinds: dict[str, dict[str, tuple[Any, list[Any]]]] = {
        "iphlpapi": {
            "GetExtendedTcpTable": (number, [pointer, pointer, flag, number, number, number]),
        },
        "kernel32": {
            "OpenProcess": (handle, [number, flag, number]),
            "GetCurrentProcess": (handle, []),
            "CloseHandle": (flag, [handle]),
        },
        "advapi32": {
            "OpenProcessToken": (flag, [handle, number, pointer]),
            "GetTokenInformation": (flag, [handle, flag, pointer, number, pointer]),
            "GetLengthSid": (number, [pointer]),
        },
    }
    for function, (result, arguments) in kinds[name].items():
        found = getattr(lib, function)
        found.restype, found.argtypes = result, arguments
    return lib


def _table(family: int) -> bytes:
    """Windows' table of the connections of ``family``: a count, and the rows."""
    lib, size = _library("iphlpapi"), ctypes.c_uint32()
    for _ in range(5):  # it can grow between two calls
        room = ctypes.create_string_buffer(size.value or 4)
        got = lib.GetExtendedTcpTable(room, ctypes.byref(size), 0, family, _CONNECTIONS, 0)
        if got == 0:
            return room.raw
        if got != _TOO_SMALL:
            break
    return bytes(4)


def processes_in(table: bytes, v6: bool, end: tuple[str, int], server_port: int) -> set[int]:
    """The processes whose own end of a connection to ``server_port`` is ``end``."""
    size, found = V6_ROW if v6 else V4_ROW, set()
    wanted = socket.inet_pton(socket.AF_INET6 if v6 else socket.AF_INET, end[0])
    for i in range(int.from_bytes(table[:4], "little")):
        row = table[4 + i * size : 4 + (i + 1) * size]
        if v6:  # address, scope, port; the same of the other end; state, process
            address, port, other, state, process = (
                row[:16],
                row[20:22],
                row[44:46],
                row[48:52],
                row[52:56],
            )
        else:  # state; address, port; the same of the other end; process
            state, address, port, other, process = (
                row[:4],
                row[4:8],
                row[8:10],
                row[16:18],
                row[20:24],
            )
        if (
            int.from_bytes(state, "little") == _ESTABLISHED
            and address == wanted
            and int.from_bytes(port, "big") == end[1]
            and int.from_bytes(other, "big") == server_port
        ):
            found.add(int.from_bytes(process, "little"))
    return found


def _user_of(process: int) -> bytes | None:
    """The security identifier of the user of a process, given by its handle."""
    kernel, security = _library("kernel32"), _library("advapi32")
    token = ctypes.c_void_p()
    if not security.OpenProcessToken(process, _TOKEN_QUERY, ctypes.byref(token)):
        return None
    try:
        size = ctypes.c_uint32()
        security.GetTokenInformation(token, _TOKEN_USER, None, 0, ctypes.byref(size))
        room = ctypes.create_string_buffer(size.value or 1)
        if not security.GetTokenInformation(
            token, _TOKEN_USER, room, size.value, ctypes.byref(size)
        ):
            return None
        sid = ctypes.cast(room, ctypes.POINTER(ctypes.c_void_p))[0]
        return ctypes.string_at(sid, security.GetLengthSid(sid))
    finally:
        kernel.CloseHandle(token)


def _mine(pid: int) -> bool:
    kernel = _library("kernel32")
    process = kernel.OpenProcess(_ASK_A_LITTLE, False, pid)
    if not process:  # another user's, or it has ended
        return False
    try:
        user = _user_of(process)
    finally:
        kernel.CloseHandle(process)
    return user is not None and user == _user_of(kernel.GetCurrentProcess())


def of_this_user(caller: tuple[str, int], server_port: int) -> bool:
    """``caller`` is the other end as the gateway's socket names it."""
    v6 = ":" in caller[0]
    owners = processes_in(
        _table(socket.AF_INET6 if v6 else socket.AF_INET), v6, caller, server_port
    )
    return bool(owners) and all(_mine(pid) for pid in owners)


__all__ = ["of_this_user", "processes_in"]
