# SPDX-License-Identifier: AGPL-3.0-or-later
"""A station's configuration on its modem (T7.8; decision 0117).

What a station says about its link comes from its configuration, and what it can do
from its adapter. ``fitted`` brings the two together before the station starts, and
refuses a station that names a link profile its adapter does not have: in the
profiles it offers and accepts in session setup, or in its beacon. ``qsy_within_timing``
turns QSY off on an adapter whose timing does not allow it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace

from pyrsos.codec.registry import Capability
from pyrsos.codec.tlv import LinkProfiles
from pyrsos.link_api import AdapterCapabilities, ProfileRef, TimingDecl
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


def qsy_within_timing(
    config: RuntimeConfig, timing: TimingDecl
) -> tuple[RuntimeConfig, str | None]:
    """QSY only on an adapter whose declared timing fits half the relative bound
    each way (decision 0101 point 2): otherwise the station neither offers nor
    accepts it, and says why (Q05, decision 0104)."""
    qsy = config.qsy
    if qsy is None or timing.meets(qsy.relative_timing_bound_ms):
        return config, None
    station = replace(config.station, capabilities=config.station.capabilities & ~Capability.QSY)
    why = (
        f"QSY off: the adapter declares {timing.tx_uncertainty_ms} ms TX and "
        f"{timing.rx_uncertainty_ms} ms RX uncertainty, over half the "
        f"{qsy.relative_timing_bound_ms} ms bound"
    )
    beacon = config.beacon
    if beacon is not None:
        beacon = replace(beacon, capabilities=beacon.capabilities & ~Capability.QSY)
    return replace(config, station=station, beacon=beacon, qsy=None), why


__all__ = ["LinkProfileError", "fitted", "qsy_within_timing"]
