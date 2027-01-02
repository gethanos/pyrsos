# SPDX-License-Identifier: AGPL-3.0-or-later
"""The file an app comes in (decision 0168): one HTML page, which names itself in a block
of JSON:

    <script type="application/json" id="pyrsos-app">
    {"name": "Weather report", "release": "1.0", "author": "SV1TEU", "licence": "AGPL-3.0-or-later",
     "profile": "0x9A41", "version": 1, "identity": "5f3c0a9be1d27488"}
    </script>

``profile`` is the number of its application profile, ``version`` that of its data format, and
``identity`` its 8 bytes in hexadecimal. ``update`` may name the https address where the newest
file of the app is (decision 0181). What else the block holds is for later and is ignored.
Nothing of the page runs here.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any

from pyrsos.codec import ProfileRef

FILE_MAX = 1_048_576  # bytes
BLOCK_ID = "pyrsos-app"
NAME_MAX = 60  # characters of each text
FOR_APPS = range(0x0100, 0x10000)  # spec 5.8: registered, and from here experimental
EXPERIMENTAL = range(0x8000, 0x10000)
UPDATE_MAX = 200  # characters of the address where its newest file is


class NotAnApp(ValueError):
    """The file is no app; the text says why, for its developer."""


@dataclass(frozen=True, slots=True)
class AppFile:
    name: str
    release: str
    author: str
    licence: str
    profile: ProfileRef
    identity: bytes
    page: str
    update: str | None = None  # the address of its newest file


class _Blocks(HTMLParser):
    """The text of every element that names an app."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: list[str] = []
        self._inside = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        given = dict(attrs)
        self._inside = (
            tag == "script"
            and given.get("id") == BLOCK_ID
            and given.get("type") == "application/json"
        )
        if self._inside:
            self.found.append("")

    def handle_endtag(self, tag: str) -> None:
        self._inside = False

    def handle_data(self, data: str) -> None:
        if self._inside:
            self.found[-1] += data


def _text(block: dict[str, Any], key: str) -> str:
    value = block.get(key)
    if not isinstance(value, str) or not value.strip():
        raise NotAnApp(f"{key!r} is missing")
    value = value.strip()
    # What is shown to an operator holds no line ends and nothing that turns text around.
    if len(value) > NAME_MAX or not value.isprintable():
        raise NotAnApp(f"{key!r} is longer than {NAME_MAX} characters or not plain text")
    return value


def is_address(text: str) -> bool:
    """Whether ``text`` is an https address on a host with a name: no port, no user and no
    number of a computer, which an operator could not tell from any other."""
    return (
        re.fullmatch(r"https://([a-z0-9-]+\.)+[a-z][a-z0-9-]+(/[!\"$-~]*)?", text, re.I) is not None
    )


def _update(block: dict[str, Any]) -> str | None:
    value = block.get("update")
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > UPDATE_MAX or not is_address(value):
        raise NotAnApp(
            f"'update' is not an address such as \"https://example.org/app.html\" of at most"
            f" {UPDATE_MAX} characters"
        )
    return value


def read_app(data: bytes) -> AppFile:
    """The app in ``data``; raises NotAnApp. Whether a registered number is its own, the gateway
    looks up when it is added (``registered.py``)."""
    if len(data) > FILE_MAX:
        raise NotAnApp(f"the file is larger than {FILE_MAX} bytes")
    try:
        page = data.decode("utf-8")
    except UnicodeDecodeError:
        raise NotAnApp("the file is not UTF-8 text") from None
    blocks = _Blocks()
    blocks.feed(page)
    blocks.close()
    if len(blocks.found) != 1:
        raise NotAnApp(f"one block of JSON with the id {BLOCK_ID!r} is needed")
    try:
        block = json.loads(blocks.found[0])
    except (ValueError, RecursionError):
        raise NotAnApp("the block is not JSON") from None
    if not isinstance(block, dict):
        raise NotAnApp("the block is not a JSON object")
    number, version, identity = (block.get(k) for k in ("profile", "version", "identity"))
    if not isinstance(number, str) or not re.fullmatch(r"0x[0-9A-Fa-f]{4}", number):
        raise NotAnApp("'profile' is not a number such as \"0x9A41\"")
    if int(number, 16) not in FOR_APPS:
        raise NotAnApp(
            "'profile' is not a number for an app: 0x8000 to 0xFFFF, or a registered one"
        )
    if type(version) is not int or not 1 <= version <= 255:
        raise NotAnApp("'version' is not a number from 1 to 255")
    if not isinstance(identity, str) or not re.fullmatch(r"[0-9A-Fa-f]{16}", identity):
        raise NotAnApp("'identity' is not 16 hexadecimal digits")
    if not int(identity, 16):
        raise NotAnApp("'identity' is all zeros: choose it at random")
    return AppFile(
        _text(block, "name"),
        _text(block, "release"),
        _text(block, "author"),
        _text(block, "licence"),
        ProfileRef(int(number, 16), version),
        bytes.fromhex(identity),
        page,
        _update(block),
    )
