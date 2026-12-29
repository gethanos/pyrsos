# SPDX-License-Identifier: AGPL-3.0-or-later
"""Windows' COM objects, as much of them as its sound needs (decision 0154).

An object is a pointer to a table of functions, called by their place in it. The process
is one multithreaded apartment, so any thread may call any object.
"""

from __future__ import annotations

import ctypes
import uuid
from collections.abc import Callable
from functools import cache, partial
from typing import Any

ALL_CONTEXTS = 23
_ENUMERATOR = "BCDE0395-E52F-467C-8E3D-C4579291692E"
_IENUMERATOR = "A95664D2-9614-4F35-A746-DE8DB63617E6"


class Guid(ctypes.Structure):
    _fields_ = [("bytes", ctypes.c_ubyte * 16)]

    def __init__(self, text: str) -> None:
        super().__init__((ctypes.c_ubyte * 16)(*uuid.UUID(text).bytes_le))


class ComError(Exception):
    def __init__(self, code: int) -> None:
        super().__init__(f"Windows error 0x{code:08X}")
        self.code = code


def check(result: int) -> int:
    """The result of a call, or ComError if it is an error."""
    if result < 0:
        raise ComError(result & 0xFFFF_FFFF)
    return result


class Com:
    """One object, released once."""

    def __init__(self, pointer: int) -> None:
        self.pointer: int | None = pointer

    def method(self, slot: int, *types: Any) -> Callable[..., int]:
        """The function in place ``slot``, which raises ComError when it fails."""
        call = self._bound(slot, ctypes.c_long, *types)
        return lambda *arguments: check(call(*arguments))

    def _bound(self, slot: int, result: Any, *types: Any) -> Callable[..., Any]:
        assert self.pointer is not None
        table = ctypes.cast(self.pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        # On 64-bit Windows a COM function is called as any C function.
        kind = ctypes.CFUNCTYPE(result, ctypes.c_void_p, *types)
        return partial(kind(table[slot]), self.pointer)

    def get(self, slot: int, *before: tuple[Any, Any]) -> Com:
        """Calls ``slot`` with ``before``, (type, value) each, for the object it gives."""
        found = ctypes.c_void_p()
        call = self.method(slot, *(kind for kind, _ in before), ctypes.POINTER(ctypes.c_void_p))
        call(*(value for _, value in before), ctypes.byref(found))
        if not found.value:
            raise ComError(0x8000_4003)  # E_POINTER
        return Com(found.value)

    def number(self, slot: int, kind: Any) -> Any:
        """The one value that ``slot`` gives."""
        value = kind()
        self.method(slot, ctypes.POINTER(kind))(ctypes.byref(value))
        return value.value

    def service(self, slot: int, interface: str, *before: tuple[Any, Any]) -> Com:
        """The object that ``slot`` gives for the ID of an interface."""
        wanted = Guid(interface)
        return self.get(slot, *before, (ctypes.POINTER(Guid), ctypes.byref(wanted)))

    def as_(self, interface: str) -> Com:
        return self.service(0, interface)

    def activate(self, slot: int, interface: str) -> Com:
        """A device's own object for ``interface``."""
        wanted = Guid(interface)
        return self.get(
            slot,
            (ctypes.POINTER(Guid), ctypes.byref(wanted)),
            (ctypes.c_uint32, ALL_CONTEXTS),
            (ctypes.c_void_p, None),
        )

    def activate_part(self, interface: str) -> Com:
        """The control ``interface`` of a part of a card."""
        return self.service(13, interface, (ctypes.c_uint32, ALL_CONTEXTS))

    def release(self) -> None:
        if self.pointer is not None:
            self._bound(2, ctypes.c_ulong)()
            self.pointer = None

    def __enter__(self) -> Com:
        return self

    def __exit__(self, *_: object) -> None:
        self.release()


@cache
def _library() -> Any:
    lib = ctypes.WinDLL("ole32")  # type: ignore[attr-defined,unused-ignore]
    pointer = ctypes.c_void_p
    lib.CoCreateInstance.argtypes = [pointer, pointer, ctypes.c_uint32, pointer, pointer]
    cookie = pointer()  # given back by the end of the process: until then it is for all threads
    check(lib.CoIncrementMTAUsage(ctypes.byref(cookie)))
    return lib


def device(endpoint: str) -> Com:
    """The sound device with Windows' ID ``endpoint``."""
    made, lib = ctypes.c_void_p(), _library()
    kind, interface = Guid(_ENUMERATOR), Guid(_IENUMERATOR)
    check(
        lib.CoCreateInstance(
            ctypes.byref(kind), None, ALL_CONTEXTS, ctypes.byref(interface), ctypes.byref(made)
        )
    )
    assert made.value is not None
    with Com(made.value) as enumerator:
        return enumerator.get(5, (ctypes.c_wchar_p, endpoint))


__all__ = ["Com", "ComError", "Guid", "check", "device"]
