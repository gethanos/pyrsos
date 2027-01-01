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
    AppProfileId.EMCOMM_FORMS: bytes.fromhex("a0cdd1799bc83bd0"),
    AppProfileId.FILE_TRANSFER: bytes.fromhex("61cd4a4154c05db8"),
    AppProfileId.EMCOMM_MAP: bytes.fromhex("17523664b679a8d9"),
}

# What these send is short and may not be able to wait, such as emergency traffic. No other app
# sends on a calling frequency (decision 0177).
ON_CALLING = frozenset({AppProfileId.EMCOMM_FORMS, AppProfileId.EMCOMM_MAP})


def is_registered(number: int, identity: bytes) -> bool:
    return REGISTERED.get(number) == identity


def sends_on_calling(number: int, identity: bytes) -> bool:
    """Whether the app may send on a calling frequency."""
    return number in ON_CALLING and is_registered(number, identity)


def may_use(number: int, identity: bytes) -> bool:
    """An experimental number is for anybody, a registered one for the app that has it."""
    return number in EXPERIMENTAL or is_registered(number, identity)
