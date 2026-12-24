# SPDX-License-Identifier: AGPL-3.0-or-later
"""A station's configuration on its modem (T7.8; decision 0117).

What a station says about its link comes from its configuration, and what it can do
from its adapter. ``fitted`` brings the two together before the station starts, and
refuses a station that names a link profile its adapter does not have: in the
profiles it offers and accepts in session setup, or in its beacon.
"""

from __future__ import annotations

from collections.abc import Iterable

from pyrsos.codec.tlv import LinkProfiles
from pyrsos.link_api import AdapterCapabilities, ProfileRef
from pyrsos.transport.runtime import RuntimeConfig


class LinkProfileError(ValueError):
    """The station names a link profile that its adapter does not have."""


def fitted(config: RuntimeConfig, capabilities: AdapterCapabilities) -> RuntimeConfig:
    """``config`` with the sizes and timers of the adapter's link profile. Raises
    LinkProfileError when the station would offer, accept or announce another."""
    _refuse("offers", config.station.link_profiles, capabilities)
    if config.beacon is not None:
        announced = (t.profiles for t in config.beacon.tlvs if isinstance(t, LinkProfiles))
        _refuse("announces", (p for profiles in announced for p in profiles), capabilities)
    return config.for_adapter(capabilities)


def _refuse(what: str, named: Iterable[ProfileRef], capabilities: AdapterCapabilities) -> None:
    missing = [p for p in named if p not in capabilities.profiles]
    if missing:
        raise LinkProfileError(
            f"the station {what} link profile {_text(missing)}, which its modem does not have"
            f" (it has {_text(capabilities.profiles)})"
        )


def _text(profiles: Iterable[ProfileRef]) -> str:
    return ", ".join(f"0x{p.profile_id:04x} v{p.version}" for p in profiles)


__all__ = ["LinkProfileError", "fitted"]
