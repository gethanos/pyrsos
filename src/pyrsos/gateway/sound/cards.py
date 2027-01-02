# SPDX-License-Identifier: AGPL-3.0-or-later
"""Which sound card is the station's (T7.8; decision 0119).

The station file names a card by its place in the USB tree and its name, as setup
found it. The card's number, which ALSA opens it by, changes from one start to
the next, so it is looked up each time and never stored. A card that is missing,
that is not the one that was there, or that cannot be told from another is not
used, and no other card takes its place by itself. When the only card of the same
name is at another place (``CardMoved``), the operator may say that it is the
station's (decision 0141). ``alsa:NAME`` names any other ALSA device, which is then
the operator's own choice; on macOS ``coreaudio:UID`` does the same (decision 0183).
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

from pyrsos.gateway.devices import DeviceRef
from pyrsos.gateway.radio.discovery import SoundCard, cards_present
from pyrsos.gateway.sound.coreaudio import COREAUDIO

ALSA = "alsa:"
_REPEATED = re.compile(r"_\d+$")  # ALSA's mark on the second card of the same name


class CardError(Exception):
    """The station's sound card cannot be used, and why."""


class CardMoved(CardError):
    """It is not at its place, and ``card``, elsewhere, is the only one of its name."""

    def __init__(self, message: str, card: SoundCard) -> None:
        super().__init__(message)
        self.card = card


def _card(ref: DeviceRef, root: Path) -> SoundCard:
    present = cards_present(root)
    found = [c for c in present if c.id == ref.id]
    others = ", ".join(f"{c.name} at {c.id}" for c in present) or "none"
    named = ref.id if ref.name is None else f"{ref.name} at {ref.id}"
    if not found:
        missing = f"the sound card {named} is missing (USB sound cards present: {others})"
        alike = [c for c in present if ref.name and _plain(c.name) == _plain(ref.name)]
        if len(alike) == 1:
            raise CardMoved(missing, alike[0])
        raise CardError(missing)
    if len(found) > 1:
        raise CardError(f"more than one sound card is at {ref.id}: {others}")
    if ref.name is not None and _plain(found[0].name) != _plain(ref.name):
        raise CardError(
            f"the sound card at {ref.id} is {found[0].name}, not {ref.name}: run setup again,"
            " or correct the station file, if it is the right one"
        )
    return found[0]


def card_title(ref: DeviceRef, root: Path = Path("/")) -> str:
    """The card's name for the operator: its USB device's, since ALSA's own is often only
    "Device". ALSA's, or the station file's, while the card is not there."""
    names = [c.usb.product_name for c in cards_present(root) if c.id == ref.id]
    return next(filter(None, names), None) or ref.name or ref.id


def _plain(name: str) -> str:
    return _REPEATED.sub("", name)


def pcm_name(ref: DeviceRef, direction: str, root: Path = Path("/")) -> str:
    """What the system opens for the station file's device, for "playback" or
    "capture". Raises CardError."""
    if ref.id.startswith(ALSA):
        return ref.id.removeprefix(ALSA)
    if ref.id.startswith(COREAUDIO):
        return ref.id.removeprefix(COREAUDIO)
    card = _card(ref, root)
    if sys.platform == "win32":
        from pyrsos.gateway.radio import windows

        names = windows.endpoints_of(card.id, direction)
    elif sys.platform == "darwin" and root == Path("/"):
        from pyrsos.gateway.radio import mac

        names = mac.endpoints_of(card.id, direction)
    else:
        letter = direction[0]
        names = [
            f"hw:{card.number},{device}"
            for device in sorted(
                int(entry.name.split("D")[1][:-1])
                for entry in (root / "sys/class/sound").glob(f"pcmC{card.number}D*{letter}")
            )
        ]
    if not names:
        raise CardError(f"the sound card {card.name} at {card.id} has no {direction}")
    return names[0]


def held_by(name: str, direction: str, root: Path = Path("/")) -> str:
    """The programs that have ``name`` ("hw:1,0") open, as far as they can be seen."""
    match = re.fullmatch(r"hw:(\d+),(\d+)", name)
    if match is None:
        return ""
    node = f"/dev/snd/pcmC{match[1]}D{match[2]}{direction[0]}"
    holders = []
    for process in (root / "proc").glob("[0-9]*"):
        try:
            if any(os.readlink(fd) == node for fd in (process / "fd").iterdir()):
                holders.append(f"{(process / 'comm').read_text().strip()} ({process.name})")
        except OSError:
            continue  # another user's, or gone
    return ", ".join(sorted(holders))


def held_message(ref: DeviceRef, name: str, direction: str, root: Path = Path("/")) -> str:
    """What to tell an operator whose card another program has open."""
    if sys.platform == "win32":
        return f"the sound card {ref.name or ref.id} is in use by another program: close it"
    if sys.platform == "darwin" and root == Path("/"):
        from pyrsos.gateway.radio import mac

        return (
            f"the sound card {ref.name or ref.id} is in use by {mac.card_held_by(name)}: close it"
        )
    who = held_by(name, direction, root)
    return (
        f"the sound card {ref.name or ref.id} is in use by {who or 'another program'}: close it,"
        " or, if it is the desktop's sound server (pipewire, wireplumber or pulseaudio), set this"
        " card to Off in the sound settings"
    )


__all__ = ["ALSA", "CardError", "CardMoved", "card_title", "held_by", "held_message", "pcm_name"]
