# SPDX-License-Identifier: AGPL-3.0-or-later
"""One direction of a sound card, whatever system it is on (decisions 0119, 0154 and 0183):
``alsa.Pcm`` on Linux, ``wasapi.WasapiStream`` on Windows, ``coreaudio.MacStream`` on macOS."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

RATES = (48_000, 44_100)
CHANNELS = {"playback": (2, 1), "capture": (1, 2)}
BUFFER_US = 80_000  # sound kept ahead of the card


class SoundError(Exception):
    """A call to the sound card failed."""

    ran_dry = False  # it ran out of sound, or its captured sound was not read in time
    held = False  # another program has the card open


class UnusableDevice(Exception):
    """The device has no format that a modem can use."""


@dataclass(frozen=True, slots=True)
class Format:
    channels: int
    rate: int


class Stream(Protocol):
    """16-bit sound in ``format``. No call waits, but for ``drop`` where
    ``drop_waits`` says so; a failed one raises SoundError."""

    drop_waits: bool  # ``drop`` returns only after as long as the buffer is

    @property
    def format(self) -> Format: ...

    def prepare(self) -> None:
        """Ready to start again, after ``drop`` or after it ran dry."""

    def start(self) -> None:
        """Capture starts here; playback by itself once its buffer is full."""

    def drop(self) -> None:
        """Stops at once; what was not played yet is thrown away."""

    def available(self) -> int:
        """Frames that can be written, or read, now."""
        ...

    def delay(self) -> int:
        """Playback: frames written and not yet played. Capture: captured, not read."""
        ...

    def write(self, sound: bytes) -> int:
        """Returns how many frames were taken."""
        ...

    def read(self, frames: int) -> bytes: ...
    def close(self) -> None: ...


__all__ = ["BUFFER_US", "CHANNELS", "RATES", "Format", "SoundError", "Stream", "UnusableDevice"]
