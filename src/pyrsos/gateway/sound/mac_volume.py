# SPDX-License-Identifier: AGPL-3.0-or-later
"""A sound card's own volumes on macOS (decision 0183): what ``volume.py`` does with ALSA's
mixer.

Percent are of the card's range in dB, in even steps. A card has one volume for all its
channels, or one for each; then all are set alike. macOS gives a card that has no volume none
here either, and the modem's sound is made quieter instead. Whenever a level is set, the
card is unmuted and does not play its input to its output.
"""

from __future__ import annotations

import contextlib
import math
from collections.abc import Iterator

from pyrsos.gateway.sound.coreaudio import (
    F32,
    INPUT,
    OUTPUT,
    THROUGH,
    U32,
    CoreAudio,
    CoreAudioError,
    Range,
    system,
)

_CHANNELS = (1, 2)
_ALL = 0


class MacMixer:
    """The volumes of a card whose devices are ``output`` and ``input_``. They are looked up
    anew for each call, so that a card that was plugged in again is found."""

    def __init__(
        self,
        output: str | None,
        input_: str | None,
        title: str | None = None,
        on: CoreAudio | None = None,
    ) -> None:
        self._places = {OUTPUT: output, INPUT: input_}
        self.title = title or "the sound card"
        self._on = on or system()

    @contextlib.contextmanager
    def _volumes(self, scope: int) -> Iterator[tuple[int, list[int], float, float]]:
        """The device, its channels with a volume, and the range of that; no channels: the
        card has none."""
        uid, on = self._places[scope], self._on
        try:
            if uid is None:
                yield 0, [], 0.0, 0.0
                return
            device = on.device(uid, self.title)
            channels = [_ALL] if on.can_set(device, "vold", scope, _ALL) else []
            channels = channels or [c for c in _CHANNELS if on.can_set(device, "vold", scope, c)]
            low = high = 0.0
            if channels:
                span = on.get(device, "vdb#", Range, scope, channels[0])
                low, high = span.low, span.high
            if not (high > low and math.isfinite(high - low)):
                channels = []
            yield device, channels, low, high
        except CoreAudioError as e:
            raise CoreAudioError(f"cannot use the volumes of {self.title}", e.code) from e

    def _percent(self, scope: int) -> int | None:
        with self._volumes(scope) as (device, channels, low, high):
            if not channels:
                return None
            now: float = self._on.get(device, "vold", F32, scope, channels[0])
            return round(100 * min(1.0, max(0.0, (now - low) / (high - low))))

    def _set(self, scope: int, percent: int) -> bool:
        on = self._on
        with self._volumes(scope) as (device, channels, low, high):
            for channel in channels:
                on.set(device, "vold", F32(low + (high - low) * percent / 100), scope, channel)
            for name, where in (("mute", scope), ("thru", THROUGH)) if device else ():
                for channel in (_ALL, *_CHANNELS):
                    if on.can_set(device, name, where, channel):
                        on.set(device, name, U32(0), where, channel)
            return bool(channels)

    def transmit(self) -> int | None:
        return self._percent(OUTPUT)

    def receive(self) -> int | None:
        return self._percent(INPUT)

    def set_transmit(self, percent: int) -> bool:
        return self._set(OUTPUT, percent)

    def set_receive(self, percent: int) -> bool:
        return self._set(INPUT, percent)

    def loudness(self) -> tuple[float, ...] | None:
        with self._volumes(OUTPUT) as (_, channels, low, high):
            if not channels:
                return None
            return tuple(low + (high - low) * p / 100 for p in range(101))


__all__ = ["MacMixer"]
