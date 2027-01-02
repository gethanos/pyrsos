# SPDX-License-Identifier: AGPL-3.0-or-later
"""The installed Hamlib: its version, its model list and a model's serial
settings (Guide 4.1; decision 0085).

The installed ``rigctl`` is the only source of models: every model it lists is
selectable, with or without a Pyrsos profile, and nothing falls back to a list
kept in Pyrsos, which would go stale. When ``rigctl`` is missing or fails, the
error says so and how to install Hamlib.

``rigctl -l`` prints fixed-width columns that a long name can overflow: the
model number, the manufacturer, the model name, the backend version, the status
and the macro name. Hamlib 4.5, 4.6 and its development branch all print the
status before the macro name. Some models have no model name, only a
manufacturer (FLRig, Thetis), and some backend versions have more than one dot
(``20231002.0.0``). A line of another shape is counted and left out, never
guessed at, so a change of layout shows as lines left out.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from pyrsos.gateway import packaged

RIGCTL = "rigctl"
RIGCTLD = "rigctld"
# On Windows the one-line installation puts Hamlib here, for this user alone.
WINDOWS_FOLDER = "Pyrsos/hamlib-w64-4.7.1/bin"
NO_WINDOW = 0x0800_0000  # for a program of the terminal, where the gateway has none
WINDOWS_OLDEST = (4, 6)  # older ones do not reach every radio over TCP (decision 0153)
INSTALL = (
    "install Pyrsos again, which brings Hamlib"
    if sys.platform == "win32"
    else "install Pyrsos.app, which has it, or Hamlib with Homebrew: brew install hamlib"
    if sys.platform == "darwin"
    else "install Hamlib, which provides rigctl and rigctld "
    "(Arch: pacman -S hamlib; Debian and Ubuntu: apt install libhamlib-utils; "
    "Fedora: dnf install hamlib)"
)
STATUSES = frozenset({"Alpha", "Untested", "Beta", "Stable", "Buggy", "Unknown"})
_LINE = re.compile(
    r"^\s*(?P<number>\d+)\s\s(?P<names>.*?)(?P<version>\d{8}(?:\.\w+)+)"
    r"\s+(?P<status>\S+)\s+(?P<macro>\S+)\s*$"
)
_MFG_WIDTH = 23  # printf("%6d  %-23s%-24s...")
_VERSION = re.compile(r"Hamlib\s+(\S+)")
_SPEED = re.compile(r"^Serial speed:\s*(\d+)\.\.(\d+)(.*)$", re.MULTILINE)


class HamlibError(Exception):
    """Hamlib is missing, failed, or printed something that cannot be read."""


@dataclass(frozen=True, slots=True)
class HamlibModel:
    number: int
    manufacturer: str
    name: str
    version: str  # the backend's version
    status: str  # Alpha, Beta, Stable, ...
    macro: str | None  # RIG_MODEL_..., None where Hamlib prints "(null)"

    @property
    def label(self) -> str:
        return f"{self.manufacturer} {self.name}" if self.name else self.manufacturer


@dataclass(frozen=True, slots=True)
class ModelList:
    models: tuple[HamlibModel, ...]
    unread: tuple[str, ...]  # lines that did not have the shape of a model line

    def find(self, number: int) -> HamlibModel | None:
        return next((m for m in self.models if m.number == number), None)

    def search(self, text: str) -> tuple[HamlibModel, ...]:
        """Models whose manufacturer and name contain every word of ``text``,
        ignoring case and the hyphens and spaces in model names."""

        def squash(s: str) -> str:
            return re.sub(r"[\s\-_/]", "", s.lower())

        words = [squash(w) for w in text.split() if squash(w)]
        return tuple(
            m for m in self.models if all(w in squash(f"{m.manufacturer} {m.name}") for w in words)
        )


@dataclass(frozen=True, slots=True)
class SerialCaps:
    """What Hamlib's capability dump says about a model's serial port, whether it can
    start the radio's tuner, and the modes it knows."""

    serial: bool  # False for a model that is not reached over a serial port
    rate_min: int | None = None
    rate_max: int | None = None  # the rate Hamlib opens the port at unless told
    hardware_handshake: bool = False  # RTS is then a flow-control line
    tune: bool = False  # the VFO operation TUNE: Hamlib starts the radio's tuner
    modes: frozenset[str] = frozenset()  # by Hamlib's names, such as PKTUSB


def parse_model_line(line: str) -> HamlibModel | None:
    match = _LINE.match(line)
    if match is None or match["status"] not in STATUSES:
        return None
    names = match["names"]
    if len(names) > _MFG_WIDTH and names[_MFG_WIDTH - 1] == " ":
        manufacturer, name = names[:_MFG_WIDTH], names[_MFG_WIDTH:]
    else:  # a manufacturer that overflowed its column: split at the first wide gap
        manufacturer, _, name = names.partition("  ")
    manufacturer, name = manufacturer.strip(), name.strip()
    if not manufacturer:
        return None
    macro = match["macro"]
    return HamlibModel(
        int(match["number"]),
        manufacturer,
        name,  # empty for a model Hamlib names by its manufacturer only
        match["version"],
        match["status"],
        None if macro == "(null)" else macro,
    )


def parse_model_list(text: str) -> ModelList:
    models: list[HamlibModel] = []
    unread: list[str] = []
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("Rig #"):
            continue
        model = parse_model_line(line)
        if model is None:
            unread.append(line)
        else:
            models.append(model)
    return ModelList(tuple(models), tuple(unread))


def parse_caps(text: str) -> SerialCaps:
    """Reads ``rigctl -m N -u``. Hamlib 4.5 writes ``8N2 CTS/RTS`` after the rates
    and later releases ``8N2, ctrl=CTS/RTS``; both name hardware handshake so."""
    port = re.search(r"^Port type:\s*(.+)$", text, re.MULTILINE)
    if port is None:
        raise HamlibError("the capability dump names no port type")
    ops = re.search(r"^VFO Ops:(.*)$", text, re.MULTILINE)
    tune = ops is not None and "TUNE" in ops.group(1).split()
    listed = re.search(r"^Mode list:(.*)$", text, re.MULTILINE)
    modes = frozenset(() if listed is None else listed.group(1).split())
    if port.group(1).strip() != "RS-232":
        return SerialCaps(False, tune=tune, modes=modes)
    speed = _SPEED.search(text)
    if speed is None:
        raise HamlibError("the capability dump of a serial model names no serial speed")
    handshake = "CTS/RTS" in speed.group(3)
    return SerialCaps(True, int(speed.group(1)), int(speed.group(2)), handshake, tune, modes)


def program(name: str) -> str:
    """What to run for Hamlib's program ``name``: the one that the installation of Pyrsos
    brought, on Windows and macOS, before any other; else the system's."""
    installed = packaged.folder()
    places = [] if installed is None else [installed / "hamlib" / "bin"]
    if sys.platform == "win32":
        places.append(Path(os.environ.get("LOCALAPPDATA", ""), WINDOWS_FOLDER))
    for place in places:
        if (own := place / (f"{name}.exe" if sys.platform == "win32" else name)).is_file():
            return str(own)
    return name


Runner = Callable[[Sequence[str]], str]


def refuse_old(version: str) -> None:
    """Raises HamlibError for a version that a station on Windows cannot use."""
    numbers = re.match(r"(\d+)\.(\d+)", version)
    if numbers is not None and (int(numbers[1]), int(numbers[2])) < WINDOWS_OLDEST:
        raise HamlibError(f"Hamlib {version} is too old for a station on Windows: {INSTALL}")


def run(args: Sequence[str], timeout_s: float = 20.0) -> str:
    """Runs a Hamlib command and returns its standard output, or HamlibError."""
    command = program(args[0])
    if sys.platform == "win32" and command == args[0] and "--version" not in args:
        refuse_old(Hamlib().version())  # not the one that the installation brought
    try:
        done = subprocess.run(
            [command, *args[1:]],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
            creationflags=NO_WINDOW if sys.platform == "win32" else 0,
        )
    except FileNotFoundError:
        raise HamlibError(f"{args[0]} was not found: {INSTALL}") from None
    except subprocess.TimeoutExpired:
        raise HamlibError(f"{' '.join(args)} did not finish in {timeout_s:g} s") from None
    except OSError as e:
        raise HamlibError(f"{args[0]} cannot be run: {e}") from None
    if done.returncode != 0:
        detail = (done.stderr or done.stdout).strip().splitlines()
        reason = detail[0] if detail else f"exit status {done.returncode}"
        raise HamlibError(f"{' '.join(args)} failed: {reason}")
    return done.stdout


class Hamlib:
    """The installed Hamlib, through ``rigctl``."""

    def __init__(self, runner: Runner = run) -> None:
        self._run = runner

    def version(self) -> str:
        match = _VERSION.search(self._run([RIGCTL, "--version"]))
        if match is None:
            raise HamlibError("rigctl --version names no Hamlib version")
        return match.group(1)

    def models(self) -> ModelList:
        found = parse_model_list(self._run([RIGCTL, "-l"]))
        if not found.models:
            raise HamlibError("rigctl -l listed no model that can be read")
        return found

    def caps(self, number: int) -> SerialCaps:
        return parse_caps(self._run([RIGCTL, "-m", str(number), "-u"]))


__all__ = [
    "INSTALL",
    "RIGCTL",
    "RIGCTLD",
    "Hamlib",
    "HamlibError",
    "HamlibModel",
    "ModelList",
    "Runner",
    "SerialCaps",
    "parse_caps",
    "parse_model_line",
    "parse_model_list",
    "program",
    "run",
]
