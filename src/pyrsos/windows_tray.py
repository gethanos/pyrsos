# SPDX-License-Identifier: AGPL-3.0-or-later
"""The flame beside Windows' clock, while a station or the demo runs (decision 0162).

``Tray`` has a thread of its own with a window that nobody sees: Windows tells it of clicks on
the icon, and of the end of the session. The work of the program stays on its main thread.
``end`` is called when the operator chooses Exit, when another program closes the window, as
the installer's advice or ``taskkill`` do, and when Windows logs off or shuts down. Windows is
then kept waiting until ``done``, or for as long as it lets a program."""

from __future__ import annotations

import ctypes
import sys
import threading
from collections.abc import Callable, Sequence
from ctypes import wintypes as w
from pathlib import Path
from typing import Any

WINDOW = "Pyrsos"  # its class, by which another program finds it
SHUTDOWN_FIRST = 0x3FF  # told of the end of the session before rigctld, which it needs until then
WM_DESTROY, WM_CLOSE, WM_QUERYENDSESSION, WM_ENDSESSION = 0x02, 0x10, 0x11, 0x16
WM_COMMAND, WM_LBUTTONDBLCLK, WM_RBUTTONUP, ON_ICON = 0x111, 0x203, 0x205, 0x8001
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 1, 2, 4, 16
MF_SEPARATOR, MF_DEFAULT = 0x800, 0x1000
IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10
TPM_RIGHTBUTTON = 2
NIIF_USER, NIIF_LARGE = 4, 0x20
SM_CXICON, SM_CXSMICON = 11, 49
MB_ERROR, MB_INFORMATION, MB_FOREGROUND = 0x10, 0x40, 0x10000
LANGUAGES = {0x08: "el", 0x0A: "es"}  # as Windows numbers them
FIRST_ITEM = 100

Handler = Any
Item = tuple[str, Callable[[], None]]


class _Class(ctypes.Structure):
    _fields_ = [
        ("style", w.UINT),
        ("handler", ctypes.c_void_p),
        ("extra", ctypes.c_int * 2),
        ("instance", w.HANDLE),
        ("icon", w.HANDLE),
        ("cursor", w.HANDLE),
        ("background", w.HANDLE),
        ("menu", w.LPCWSTR),
        ("name", w.LPCWSTR),
    ]


class _Icon(ctypes.Structure):
    """NOTIFYICONDATAW."""

    _fields_ = [
        ("size", w.DWORD),
        ("window", w.HWND),
        ("id", w.UINT),
        ("flags", w.UINT),
        ("message", w.UINT),
        ("icon", w.HANDLE),
        ("tip", w.WCHAR * 128),
        ("state", w.DWORD),
        ("state_mask", w.DWORD),
        ("info", w.WCHAR * 256),
        ("version", w.UINT),
        ("title", w.WCHAR * 64),
        ("info_flags", w.DWORD),
        ("guid", ctypes.c_byte * 16),
        ("balloon_icon", w.HANDLE),
    ]


def _library(name: str, functions: Sequence[tuple[str, Any, list[Any]]]) -> Any:
    lib = ctypes.WinDLL(name, use_last_error=True)  # type: ignore[attr-defined,unused-ignore]
    for function, result, arguments in functions:
        f = getattr(lib, function)
        f.restype, f.argtypes = result, arguments
    return lib


def _user32() -> Any:
    number, text, handle = ctypes.c_ssize_t, w.LPCWSTR, w.HANDLE
    return _library(
        "user32",
        [
            ("DefWindowProcW", number, [w.HWND, w.UINT, w.WPARAM, w.LPARAM]),
            ("RegisterClassW", w.ATOM, [ctypes.POINTER(_Class)]),
            ("UnregisterClassW", w.BOOL, [text, handle]),
            (
                "CreateWindowExW",
                w.HWND,
                [w.DWORD, text, text, w.DWORD, *[ctypes.c_int] * 4, *[handle] * 3, w.LPVOID],
            ),
            ("DestroyWindow", w.BOOL, [w.HWND]),
            ("GetMessageW", ctypes.c_int, [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT]),
            ("DispatchMessageW", number, [ctypes.POINTER(w.MSG)]),
            ("PostMessageW", w.BOOL, [w.HWND, w.UINT, w.WPARAM, w.LPARAM]),
            ("PostQuitMessage", None, [ctypes.c_int]),
            ("RegisterWindowMessageW", w.UINT, [text]),
            ("LoadImageW", handle, [handle, text, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT]),
            ("CreatePopupMenu", handle, []),
            ("DestroyMenu", w.BOOL, [handle]),
            ("AppendMenuW", w.BOOL, [handle, w.UINT, w.WPARAM, text]),
            ("GetCursorPos", w.BOOL, [ctypes.POINTER(w.POINT)]),
            ("SetForegroundWindow", w.BOOL, [w.HWND]),
            (
                "TrackPopupMenu",
                w.BOOL,
                [handle, w.UINT, *[ctypes.c_int] * 3, w.HWND, w.LPVOID],
            ),
            ("GetSystemMetrics", ctypes.c_int, [ctypes.c_int]),
            ("MessageBoxW", ctypes.c_int, [w.HWND, text, text, w.UINT]),
        ],
    )


def _kernel32() -> Any:
    return _library(
        "kernel32",
        [
            ("GetModuleHandleW", w.HANDLE, [w.LPCWSTR]),
            ("SetProcessShutdownParameters", w.BOOL, [w.DWORD, w.DWORD]),
            ("GetUserDefaultUILanguage", w.WORD, []),
        ],
    )


def language() -> str:
    """In which language Windows speaks to this user; empty for one that has no texts here."""
    if sys.platform != "win32":
        return ""
    return LANGUAGES.get(_kernel32().GetUserDefaultUILanguage() & 0xFF, "")


def say(text: str, error: bool = False) -> None:
    """A message of Windows; returns when it is closed."""
    kind = (MB_ERROR if error else MB_INFORMATION) | MB_FOREGROUND
    _user32().MessageBoxW(None, text, WINDOW, kind)


class Tray:
    """``items`` are the menu's texts and what each does; a double click does the first. The
    last ends the program: ``end``."""

    def __init__(self, icon: Path, tip: str, items: Sequence[Item], end: Item) -> None:
        self.icon, self.tip, self.items, self.end = icon, tip, [*items, end], end[1]
        self.done = threading.Event()  # the program has ended its work
        self._ready = threading.Event()
        self._window: int | None = None
        self._user, self._data = _user32(), _Icon()
        self._thread = threading.Thread(target=self._run, name="tray", daemon=True)

    def __enter__(self) -> Tray:
        _kernel32().SetProcessShutdownParameters(SHUTDOWN_FIRST, 0)
        self._thread.start()
        self._ready.wait(10)
        return self

    def __exit__(self, *_: object) -> None:
        self.done.set()
        if self._window is not None:
            self._user.PostMessageW(self._window, WM_COMMAND, 0, 0)  # it ends its thread
        self._thread.join(5)

    def notify(self, title: str, text: str) -> None:
        self._data.title, self._data.info = title, text
        self._data.info_flags = NIIF_USER | NIIF_LARGE
        self._show(NIM_MODIFY, NIF_INFO)

    def _show(self, what: int, flags: int) -> bool:
        self._data.flags = flags
        shell = _library("shell32", [("Shell_NotifyIconW", w.BOOL, [w.DWORD, w.LPVOID])])
        return bool(shell.Shell_NotifyIconW(what, ctypes.byref(self._data)))

    def _add(self) -> None:
        self._show(NIM_ADD, NIF_MESSAGE | NIF_ICON | NIF_TIP)

    def _run(self) -> None:
        user, prototype = (
            self._user,
            ctypes.WINFUNCTYPE(  # type: ignore[attr-defined,unused-ignore]
                ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM
            ),
        )
        handler = prototype(self._told)  # kept by this frame for as long as the window lives
        self._taskbar_is_new = user.RegisterWindowMessageW("TaskbarCreated")
        here = _kernel32().GetModuleHandleW(None)
        address = ctypes.cast(handler, ctypes.c_void_p).value
        user.RegisterClassW(ctypes.byref(_Class(handler=address, instance=here, name=WINDOW)))
        self._window = user.CreateWindowExW(
            0, WINDOW, WINDOW, 0, 0, 0, 0, 0, None, None, here, None
        )
        small, large = (
            user.LoadImageW(None, str(self.icon), IMAGE_ICON, size, size, LR_LOADFROMFILE)
            for size in map(user.GetSystemMetrics, (SM_CXSMICON, SM_CXICON))
        )
        d = self._data
        d.size, d.window, d.id = ctypes.sizeof(_Icon), self._window, 1
        d.message, d.icon, d.balloon_icon, d.tip = ON_ICON, small, large, self.tip
        self._add()
        self._ready.set()
        message = w.MSG()
        while user.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            user.DispatchMessageW(ctypes.byref(message))
        self._show(NIM_DELETE, 0)
        user.UnregisterClassW(WINDOW, here)  # its handler goes with this frame

    def _told(self, window: int, what: int, wparam: int, lparam: int) -> int:
        if what == ON_ICON and lparam == WM_LBUTTONDBLCLK:
            self.items[0][1]()
        elif what == ON_ICON and lparam == WM_RBUTTONUP:
            self._menu(window)
        elif what == WM_COMMAND and wparam == 0:
            self._user.DestroyWindow(window)
        elif what == WM_COMMAND and 0 <= wparam - FIRST_ITEM < len(self.items):
            self.items[wparam - FIRST_ITEM][1]()
        elif what == WM_CLOSE:
            self.end()
        elif what == WM_QUERYENDSESSION:
            return 1
        elif what == WM_ENDSESSION:
            if wparam:  # the program is ended as soon as this returns
                self.end()
                self.done.wait()
        elif what == WM_DESTROY:
            self._user.PostQuitMessage(0)
        elif what == self._taskbar_is_new:  # Explorer started again
            self._add()
        else:
            return int(self._user.DefWindowProcW(window, what, wparam, lparam))
        return 0

    def _menu(self, window: int) -> None:
        user, menu, at = self._user, self._user.CreatePopupMenu(), w.POINT()
        for n, (text, _) in enumerate(self.items):
            if n == len(self.items) - 1:
                user.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            user.AppendMenuW(menu, MF_DEFAULT if n == 0 else 0, FIRST_ITEM + n, text)
        user.GetCursorPos(ctypes.byref(at))
        user.SetForegroundWindow(window)  # else the menu stays when one clicks elsewhere
        user.TrackPopupMenu(menu, TPM_RIGHTBUTTON, at.x, at.y, 0, window, None)
        user.DestroyMenu(menu)
