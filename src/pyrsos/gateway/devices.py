# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finding the station's serial and audio devices again (Guide 4.1; decision 0018).

Devices are saved by a stable identifier (``/dev/serial/by-id/...``, the USB
path of a sound card) with their name beside it. Where the platform renumbers
devices, the identifier may be gone; the device with the saved name is then
used only when exactly one present device has that name, never a guess between
two.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DeviceRef:
    id: str
    name: str | None = None


@dataclass(frozen=True, slots=True)
class Device:
    id: str
    name: str


class DeviceError(Exception):
    pass


class DeviceAbsent(DeviceError):
    """It is not connected."""


def resolve(saved: DeviceRef, present: Sequence[Device]) -> Device:
    """The present device the station file means, or DeviceError; DeviceAbsent when it is not
    connected."""
    for device in present:
        if device.id == saved.id:
            return device
    if saved.name is None:
        raise DeviceAbsent(f"device {saved.id} is not present")
    named = [d for d in present if d.name == saved.name]
    if len(named) == 1:
        return named[0]
    if not named:
        raise DeviceAbsent(f"device {saved.id} ({saved.name}) is not present")
    raise DeviceError(
        f"device {saved.id} is gone and {len(named)} devices are named {saved.name!r}: "
        "choose one in the station file"
    )
