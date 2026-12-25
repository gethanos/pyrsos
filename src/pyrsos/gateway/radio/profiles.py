# SPDX-License-Identifier: AGPL-3.0-or-later
"""Radio profiles: data files shipped with the gateway (Guide 4.1; decision 0084).

A profile is a thin layer over Hamlib. It names the Hamlib model, the USB
identity that lets discovery suggest the model, the recommended PTT method, the
CAT rate to set on the radio, a hint for the radio's sound card, the turnaround
allowance, the duty-cycle fraction, the radio menu checklist and who verified
the profile on real hardware. Radios do not affect interoperability, so profiles are gateway data,
not a specification registry.

One TOML file per radio in ``profiles/``; the file name without ``.toml`` is the
profile ID that a station file names in ``radio.model``. Every file is checked in
full when the profiles are loaded, and every problem is reported at once, as for
the station file (decision 0052). ``verified_by`` names who ran the radio-side
procedure on the radio (TESTING.md, "Verifying your radio"), whose results are
recorded in docs/radios/ under the profile ID; it says what was measured, not that
every way of using the radio is safe. ``turnaround_ms`` and ``duty_fraction`` stay
conservative defaults until measured with a modem, verified or not.

    name = "Icom IC-7300"
    hamlib_model = 3073
    ptt = "rts"
    serial_speed = 19200                   # optional; Hamlib's default when left out
    turnaround_ms = 300
    duty_fraction = 0.5
    tune_w = 10                            # optional; the power of its tuner's carrier
    verified_by = []
    checklist = ["SET > Connectors > DATA MOD: USB"]

    [usb]
    vendor = "10c4"
    product = "ea60"
    serial_prefix = "IC-7300"

    [audio]
    name = "USB Audio CODEC"
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from importlib import resources
from importlib.resources.abc import Traversable
from typing import Any

PTT_METHODS = ("cat", "rts", "dtr", "vox")
SERIAL_SPEEDS = (1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200)

# Makers of USB serial bridge chips used in radios and interfaces alike: their
# vendor ID alone says nothing about which device the chip is in.
GENERIC_BRIDGE_VENDORS = frozenset(
    {"10c4", "1a86", "0403", "067b"}
)  # Silicon Labs, WCH, FTDI, Prolific

_ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
_HEX4 = re.compile(r"^[0-9a-f]{4}$")
_TOP = {
    "name",
    "hamlib_model",
    "ptt",
    "serial_speed",
    "turnaround_ms",
    "duty_fraction",
    "tune_w",
    "verified_by",
    "checklist",
    "usb",
    "audio",
}
_REQUIRED = {"name", "hamlib_model", "ptt", "turnaround_ms", "duty_fraction", "verified_by"}
_USB = {"vendor", "product", "serial_prefix"}
_AUDIO = {"name"}


class ProfileError(Exception):
    """A profile file cannot be used; ``problems`` lists every reason."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


@dataclass(frozen=True, slots=True)
class UsbMatch:
    """The USB identity of a radio's CAT port. Vendor and product alone often name
    a generic bridge chip used by many radios; ``serial_prefix`` narrows the
    match where the radio writes its model into the USB serial number string."""

    vendor: str  # four lowercase hex digits
    product: str
    serial_prefix: str | None = None

    @property
    def names_radio(self) -> bool:
        """True when a match identifies the radio itself: by the model in its USB
        serial number string, or by a vendor that is not a maker of generic bridge
        chips. A match by a bridge chip alone (Yaesu's CP2105) does not, because an
        interface built on the same chip matches it too (decision 0085)."""
        return self.serial_prefix is not None or self.vendor not in GENERIC_BRIDGE_VENDORS

    def matches(self, vendor: str, product: str, serial: str | None) -> bool:
        if (vendor, product) != (self.vendor, self.product):
            return False
        if self.serial_prefix is None:
            return True
        return serial is not None and serial.startswith(self.serial_prefix)


@dataclass(frozen=True, slots=True)
class RadioProfile:
    id: str
    name: str
    hamlib_model: int
    ptt: str  # the recommended PTT method, one of PTT_METHODS
    turnaround_ms: int  # T/R switching and AGC recovery after own transmission
    duty_fraction: float  # of the rolling window (spec 13.3)
    verified_by: tuple[str, ...]  # callsigns that ran the procedure; see docs/radios/
    checklist: tuple[str, ...] = ()
    usb: UsbMatch | None = None
    audio_name: str | None = None  # what the radio's sound card reports, a hint only
    serial_speed: int | None = None  # the CAT rate to set on the radio; None: Hamlib's default
    tune_w: int | None = None  # what its tuner's carrier is sent with; None: not known

    @property
    def verified(self) -> bool:
        return bool(self.verified_by)


def _text(value: Any) -> bool:
    return isinstance(value, str) and value.strip() == value and value != ""


def _integer(value: Any, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def parse_profile(profile_id: str, data: Mapping[str, Any]) -> RadioProfile:
    """Checks one profile's data in full; raises ProfileError listing every problem."""
    problems: list[str] = []

    def bad(message: str) -> None:
        problems.append(f"{profile_id}: {message}")

    if not _ID.match(profile_id):
        bad("the file name must be lowercase letters and digits joined by hyphens")
    for key in sorted(set(data) - _TOP):
        bad(f"unknown key {key}")
    for key in sorted(_REQUIRED - set(data)):
        bad(f"{key} is missing")

    name = data.get("name", "")
    if "name" in data and not _text(name):
        bad("name must be non-empty text")
    model = data.get("hamlib_model", 0)
    if "hamlib_model" in data and not _integer(model, 1, 999_999):
        bad(f"hamlib_model must be a Hamlib model number, not {model!r}")
    ptt = data.get("ptt", "cat")
    if ptt not in PTT_METHODS:
        bad(f"ptt must be one of {list(PTT_METHODS)}, not {ptt!r}")
    speed = data.get("serial_speed")
    if speed is not None and (isinstance(speed, bool) or speed not in SERIAL_SPEEDS):
        bad(f"serial_speed must be one of {list(SERIAL_SPEEDS)}, not {speed!r}")
    turnaround = data.get("turnaround_ms", 0)
    if "turnaround_ms" in data and not _integer(turnaround, 0, 5_000):
        bad(f"turnaround_ms must be 0 to 5000, not {turnaround!r}")
    duty = data.get("duty_fraction", 0.0)
    if "duty_fraction" in data and (
        isinstance(duty, bool) or not isinstance(duty, int | float) or not 0.01 <= duty <= 1.0
    ):
        bad(f"duty_fraction must be 0.01 to 1.0, not {duty!r}")
    verified = data.get("verified_by", [])
    if not isinstance(verified, list) or not all(_text(v) for v in verified):
        bad("verified_by must be a list of callsigns")
        verified = []
    checklist = data.get("checklist", [])
    if not isinstance(checklist, list) or not all(_text(v) for v in checklist):
        bad("checklist must be a list of non-empty text")
        checklist = []

    usb = None
    table = data.get("usb")
    if table is not None:
        if not isinstance(table, Mapping):
            bad("[usb] must be a table")
        else:
            for key in sorted(set(table) - _USB):
                bad(f"unknown key usb.{key}")
            vendor, product = table.get("vendor"), table.get("product")
            prefix = table.get("serial_prefix")
            if not (isinstance(vendor, str) and _HEX4.match(vendor)):
                bad(f"usb.vendor must be four lowercase hex digits, not {vendor!r}")
            if not (isinstance(product, str) and _HEX4.match(product)):
                bad(f"usb.product must be four lowercase hex digits, not {product!r}")
            if prefix is not None and not _text(prefix):
                bad("usb.serial_prefix must be non-empty text")
            if not problems:
                usb = UsbMatch(str(vendor), str(product), prefix)

    tune_w = data.get("tune_w")
    if tune_w is not None and not _integer(tune_w, 1, 100):
        bad("tune_w must be a whole number from 1 to 100")

    audio_name = None
    table = data.get("audio")
    if table is not None:
        if not isinstance(table, Mapping):
            bad("[audio] must be a table")
        else:
            for key in sorted(set(table) - _AUDIO):
                bad(f"unknown key audio.{key}")
            audio_name = table.get("name")
            if audio_name is not None and not _text(audio_name):
                bad("audio.name must be non-empty text")

    if problems:
        raise ProfileError(problems)
    return RadioProfile(
        profile_id,
        name,
        model,
        ptt,
        turnaround,
        float(duty),
        tuple(verified),
        tuple(checklist),
        usb,
        audio_name,
        speed,
        tune_w,
    )


def read_profiles(files: Iterable[Traversable]) -> dict[str, RadioProfile]:
    """Every ``*.toml`` file among ``files``, by profile ID; raises ProfileError
    listing every problem in every file."""
    profiles: dict[str, RadioProfile] = {}
    names: dict[str, str] = {}
    problems: list[str] = []
    for file in sorted(files, key=lambda f: f.name):
        if not file.name.endswith(".toml"):
            continue
        profile_id = file.name.removesuffix(".toml")
        try:
            data = tomllib.loads(file.read_text(encoding="utf-8"))
            profile = parse_profile(profile_id, data)
        except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
            problems.append(f"{profile_id}: cannot be read in full: {e}")
            continue
        except ProfileError as e:
            problems.extend(e.problems)
            continue
        if profile.name in names:
            problems.append(f"{profile_id}: name {profile.name!r} is also {names[profile.name]}")
        names[profile.name] = profile_id
        profiles[profile_id] = profile
    if problems:
        raise ProfileError(problems)
    return profiles


@cache
def load_profiles() -> Mapping[str, RadioProfile]:
    """The profiles shipped with the gateway, by ID."""
    return read_profiles(resources.files("pyrsos.gateway.radio").joinpath("profiles").iterdir())


def suggest(
    profiles: Iterable[RadioProfile], vendor: str, product: str, serial: str | None
) -> tuple[str, ...]:
    """Profile IDs whose USB identity matches, the ones matched by serial number
    first. A suggestion only: the radio identifies itself through Hamlib and the
    operator confirms (Guide 4.1)."""
    found = [p for p in profiles if p.usb is not None and p.usb.matches(vendor, product, serial)]
    found.sort(key=lambda p: (p.usb is None or p.usb.serial_prefix is None, p.id))
    return tuple(p.id for p in found)


__all__ = [
    "GENERIC_BRIDGE_VENDORS",
    "PTT_METHODS",
    "SERIAL_SPEEDS",
    "ProfileError",
    "RadioProfile",
    "UsbMatch",
    "load_profiles",
    "parse_profile",
    "read_profiles",
    "suggest",
]
