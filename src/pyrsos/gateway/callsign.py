# SPDX-License-Identifier: AGPL-3.0-or-later
"""The station's callsign with a prefix and a suffix (specification 4.1; decision 0175).

The station file has the operator's callsign. What he puts before and after it on the page is
in the store: DL/SV1TEU while abroad, SV1TEU/P away from home. Each is a station of its own on
the air, so the gateway starts anew with it."""

from __future__ import annotations

import asyncio

from pyrsos.codec.callsign import is_canonical
from pyrsos.gateway.station_setup import InvalidChoice
from pyrsos.gateway.store import Store


def parts(callsign: str) -> tuple[str, str, str]:
    """Prefix, home callsign and suffix of a callsign as somebody typed it. The home callsign is
    the part that looks most like one: with a digit and a letter at its end, the longest, and
    of two alike the last, since suffixes are short."""
    found = callsign.split("/")

    def like_a_callsign(at: int) -> tuple[bool, int, int]:
        part = found[at]
        return part[-1:].isalpha() and any(c.isdigit() for c in part), len(part), at

    home = max(range(len(found)), key=like_a_callsign)
    return "/".join(found[:home]), found[home], "/".join(found[home + 1 :])


def joined(prefix: str, home: str, suffix: str) -> str:
    return "/".join(part for part in (prefix, home, suffix) if part)


class OwnCallsign:
    """The callsign in use, and the operator's choice of another prefix or suffix. A choice
    that does not go with the station file's callsign, as after a change of that, does not
    count."""

    def __init__(self, by_file: str, store: Store) -> None:
        self.store = store
        self.prefix, self.home, self.suffix = parts(by_file)
        chosen = store.callsign_parts()
        if chosen is not None and is_canonical(joined(chosen[0], self.home, chosen[1])):
            self.prefix, self.suffix = chosen
        self.changed = asyncio.Event()  # the operator chose: start anew

    @property
    def in_use(self) -> str:
        return joined(self.prefix, self.home, self.suffix)

    def view(self) -> dict[str, str]:
        return {
            "callsign": self.in_use,
            "prefix": self.prefix,
            "home": self.home,
            "suffix": self.suffix,
        }

    def check(self, prefix: str, suffix: str) -> tuple[str, str]:
        """Both as they go on the air. A slash typed with them is no mistake."""
        prefix, suffix = (text.strip().upper().strip("/") for text in (prefix, suffix))
        if not is_canonical(joined(prefix, self.home, suffix)):
            raise InvalidChoice("Letters, digits and /, at most 12 with your callsign.")
        return prefix, suffix

    def choose(self, prefix: str, suffix: str) -> None:
        if (prefix, suffix) != (self.prefix, self.suffix):
            self.store.set_callsign_parts(prefix, suffix)
            self.changed.set()


__all__ = ["OwnCallsign", "joined", "parts"]
