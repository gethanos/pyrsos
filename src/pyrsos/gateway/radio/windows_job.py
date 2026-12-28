# SPDX-License-Identifier: AGPL-3.0-or-later
"""Processes that end with this one on Windows (decision 0153).

A job object holds them, and Windows ends all of a job's processes when the last handle to
the job is closed. This process has the only one and never closes it, so that happens when
it ends, however it ends. On Linux ``rigctld`` asks the kernel for the same (0089).
"""

from __future__ import annotations

import ctypes
from functools import cache
from typing import Any

_LIMITS = 9  # JobObjectExtendedLimitInformation
_KILL_ON_CLOSE = 0x2000
_TO_ASSIGN = 0x0100 | 0x0001  # set its quota, end it


class _Limits(ctypes.Structure):
    """JOBOBJECT_EXTENDED_LIMIT_INFORMATION, of which one flag is used."""

    _fields_ = [
        ("times", ctypes.c_int64 * 2),
        ("flags", ctypes.c_uint32),
        ("working_set", ctypes.c_size_t * 2),
        ("processes", ctypes.c_uint32),
        ("affinity", ctypes.c_size_t),
        ("priority", ctypes.c_uint32 * 2),
        ("io", ctypes.c_uint64 * 6),
        ("memory", ctypes.c_size_t * 4),
    ]


@cache
def _library() -> Any:
    lib = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined,unused-ignore]
    handle, number, flag = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int
    for name, result, arguments in (
        ("CreateJobObjectW", handle, [ctypes.c_void_p, ctypes.c_wchar_p]),
        ("SetInformationJobObject", flag, [handle, flag, ctypes.c_void_p, number]),
        ("AssignProcessToJobObject", flag, [handle, handle]),
        ("OpenProcess", handle, [number, flag, number]),
        ("CloseHandle", flag, [handle]),
    ):
        function = getattr(lib, name)
        function.restype, function.argtypes = result, arguments
    return lib


def _error() -> OSError:
    code = ctypes.get_last_error()  # type: ignore[attr-defined,unused-ignore]
    failure: OSError = ctypes.WinError(code)  # type: ignore[attr-defined,unused-ignore]
    return failure


@cache
def _job() -> int:
    lib = _library()
    job: int | None = lib.CreateJobObjectW(None, None)
    if not job:
        raise _error()
    limits = _Limits(flags=_KILL_ON_CLOSE)
    if not lib.SetInformationJobObject(job, _LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)):
        raise _error()
    return job


def ends_with_this_one(pid: int) -> None:
    """The process ``pid`` ends when this one does; raises OSError."""
    lib, job = _library(), _job()
    process = lib.OpenProcess(_TO_ASSIGN, False, pid)
    if not process:
        raise _error()
    try:
        if not lib.AssignProcessToJobObject(job, process):
            raise _error()
    finally:
        lib.CloseHandle(process)


__all__ = ["ends_with_this_one"]
