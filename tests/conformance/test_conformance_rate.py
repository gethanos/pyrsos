# SPDX-License-Identifier: AGPL-3.0-or-later
"""Receiver-driven rate control through two station runtimes: spec A.5, K04 (T4.9)."""

from __future__ import annotations

import pytest

from pyrsos.adapters.sim.burst import DataBurst, decode_burst
from pyrsos.codec import ProfileRef
from pyrsos.codec.registry import Capability
from pyrsos.sim import PathModel, Simulation
from pyrsos.sim.channel import Delivery
from pyrsos.state import AppSupport, RecordDone, StationConfig
from pyrsos.transport.runtime import Answer, RuntimeConfig
from tests.sim.test_runtime_in_simulation import SIM, A, B, connected
from tests.sim_runtime import RuntimeStation, on_the_modem, runtime_station

pytestmark = pytest.mark.skipif(
    on_the_modem(), reason="Pyrsos-SIM's rate control; the modem's is in test_datac_stations"
)

IM = AppSupport(ProfileRef(0x0001, 1))


def rate_pair(
    seed: int, snr_db: float = 12.0
) -> tuple[Simulation, RuntimeStation, RuntimeStation, int]:
    sim = Simulation(seed, PathModel(delay_ms=100, snr_db=snr_db))
    cfg = lambda call: RuntimeConfig(  # noqa: E731
        StationConfig(call, (SIM,), Capability.DATAGRAM, 100_000, 64), (IM,), auto_accept=True
    )
    a = runtime_station(sim, cfg(A), duty_fraction=1.0, rate_control=True)
    b = runtime_station(sim, cfg(B), duty_fraction=1.0, rate_control=True)
    for s in (a, b):
        s.runtime.start()
    sim.run(until_ms=130_000)
    key = connected(sim, a, b)
    b.runtime.register_application(IM.app, lambda r: Answer(True))
    return sim, a, b, key


def stream(
    sim: Simulation, a: RuntimeStation, key: int, records: int, size: int = 1_000
) -> list[RecordDone]:
    sent = 0
    for _ in range(4_000):
        done = [r for _, _, r in a.runtime.record_results if isinstance(r, RecordDone)]
        while sent < records and sent - len(done) < 8:
            a.runtime.send_record(key, 1, bytes([sent % 256]) * size)
            sent += 1
        if len(done) == records:
            return done
        sim.run(until_ms=sim.now_ms + 2_000)
    return [r for _, _, r in a.runtime.record_results if isinstance(r, RecordDone)]


def test_a_clean_link_climbs_to_the_fastest_mode_on_both_sides() -> None:
    sim, a, b, key = rate_pair(seed=51)
    done = stream(sim, a, key, 60)
    assert len(done) == 60 and all(r.outcome.value == "accepted" for r in done)
    assert a.adapter.rate.tx_confirmed == b.adapter.rate.rx_confirmed == 2  # 12 dB: up to mode 2


@pytest.mark.conformance("K04")
def test_K04_upshift_with_its_first_bursts_lost_rolls_back() -> None:
    # B asks A for mode 1; A accepts, but every data burst in the new mode is
    # lost until A gives up. Both end in the last mode they both confirmed, the
    # robust mode stays usable, and the records still arrive (invariant 10).
    sim, a, b, key = rate_pair(seed=52, snr_db=5.0)  # 5 dB: mode 1 at most
    original = b.adapter._arrive
    lost = {"n": 0}

    def arrive(delivery: Delivery) -> None:
        burst = decode_burst(delivery.burst)
        rx = b.adapter.rate
        if (
            isinstance(burst, DataBurst)
            and rx.rx_request
            and rx.rx_accepted
            and burst.mode == rx.rx_request[1]
        ):
            lost["n"] += 1
            return  # lost on the way
        original(delivery)

    b.adapter._arrive = arrive  # type: ignore[method-assign]
    done = stream(sim, a, key, 30)
    assert lost["n"] >= 1
    assert any("no confirmation of mode 1" in line for line in a.adapter.rate.log)
    assert a.adapter.rate.tx_confirmed == b.adapter.rate.rx_confirmed == 0  # last confirmed
    assert len(done) == 30 and all(r.outcome.value == "accepted" for r in done)  # robust usable
