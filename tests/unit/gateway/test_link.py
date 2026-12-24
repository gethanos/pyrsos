# SPDX-License-Identifier: AGPL-3.0-or-later
"""A station offers, accepts and announces only link profiles its adapter has (T7.8;
decision 0117)."""

import dataclasses

import pytest

from pyrsos.adapters.sim import profile as sim_profile
from pyrsos.codec import ProfileRef
from pyrsos.codec.registry import Capability
from pyrsos.codec.tlv import LinkProfiles
from pyrsos.gateway.link import LinkProfileError, fitted
from pyrsos.sim import Simulation
from pyrsos.state import BeaconConfig, StationConfig
from pyrsos.transport.runtime import RuntimeConfig
from tests.sim_runtime import SIM, runtime_station

CALL = "SV1TEU"
OTHER = ProfileRef(0x80FF, 1)
NEWER = ProfileRef(SIM.profile_id, 2)


def config(*offered: ProfileRef, announced: tuple[ProfileRef, ...] = (SIM,)) -> RuntimeConfig:
    station = StationConfig(CALL, offered, Capability.DATAGRAM, 4096, 64)
    beacon = BeaconConfig(CALL, Capability.DATAGRAM, 1, (LinkProfiles(announced),))
    return RuntimeConfig(station, beacon=beacon)


@pytest.mark.parametrize("offered", [(OTHER,), (SIM, OTHER), (NEWER,)])
def test_a_station_with_a_profile_its_adapter_does_not_have_does_not_start(
    offered: tuple[ProfileRef, ...],
) -> None:
    sim = Simulation(1)
    with pytest.raises(LinkProfileError, match="offers link profile 0x80.*it has 0x8001 v1"):
        runtime_station(sim, config(*offered), link_profiles=(SIM,))


def test_nor_does_one_that_announces_it() -> None:
    with pytest.raises(LinkProfileError, match="announces link profile 0x80ff v1"):
        runtime_station(Simulation(1), config(SIM, announced=(SIM, OTHER)), link_profiles=(SIM,))


def test_a_station_on_its_adapters_profile_takes_its_sizes() -> None:
    capabilities = dataclasses.replace(sim_profile.capabilities(), mtu=124)
    used = fitted(config(SIM), capabilities)
    assert used.context.mtu == 124 and used.station.link_profiles == (SIM,)
    both = dataclasses.replace(capabilities, profiles=(OTHER, SIM))
    assert fitted(config(SIM), both).station.link_profiles == (SIM,)  # it need not offer all
