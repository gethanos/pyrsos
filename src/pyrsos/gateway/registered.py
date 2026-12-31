# SPDX-License-Identifier: AGPL-3.0-or-later
"""The apps with a registered number, and the identity of each, as in
docs/registry/app-profiles.toml (decision 0173). A new one is known from the release that has it
here. The identity tells which app a number was given to; it proves nothing about who made a file.
"""

from pyrsos.codec.registry import AppProfileId
from pyrsos.gateway.appfile import EXPERIMENTAL

REGISTERED: dict[int, bytes] = {
    AppProfileId.WEATHER_REPORT: bytes.fromhex("2e60514053d6cf6b"),
    AppProfileId.FOUR_IN_A_ROW: bytes.fromhex("8bdb11425ec8e73f"),
    AppProfileId.FORMS: bytes.fromhex("a0cdd1799bc83bd0"),
}


def is_registered(number: int, identity: bytes) -> bool:
    return REGISTERED.get(number) == identity


def may_use(number: int, identity: bytes) -> bool:
    """An experimental number is for anybody, a registered one for the app that has it."""
    return number in EXPERIMENTAL or is_registered(number, identity)
