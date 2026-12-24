# SPDX-License-Identifier: AGPL-3.0-or-later
"""A burst that the controller ends early, seen by the transport and the modem
(decision 0119)."""

from collections.abc import Callable, Iterator
from contextlib import nullcontext

import pytest

from pyrsos.gateway.txcontrol import SimRadio, TxController, run_now
from pyrsos.link_api import TxJob
from pyrsos.sim import Simulation
from pyrsos.state import Phase
from tests.codec2 import needs_codec2
from tests.sim.test_runtime_in_simulation import IM, A, B, _job_outcomes, cfg, pair
from tests.sim_runtime import RuntimeStation, on_the_modem, runtime_station, the_modem

CAUSES: dict[str, Callable[[TxController], None]] = {
    "emergency stop": lambda ctl: run_now(ctl.emergency_stop()),
    "radio fault": lambda ctl: ctl.radio_fault(),
    "adapter fault": lambda ctl: ctl.adapter_fault("failed"),
    "watchdog": lambda ctl: ctl._watchdog(ctl._grant),  # type: ignore[arg-type]
}


@pytest.fixture(params=["simulated", pytest.param("modem", marks=needs_codec2)])
def stations(request: pytest.FixtureRequest) -> Iterator[None]:
    if request.param == "modem":
        pytest.importorskip("numpy")
    with the_modem() if request.param == "modem" else nullcontext():
        yield


def sounding(station: RuntimeStation) -> bool:
    return station.port.bench.devices[A]._burst is not None  # type: ignore[attr-defined,no-any-return]


@pytest.mark.parametrize("cause", CAUSES)
def test_a_burst_ended_early_counts_as_not_sent(stations: None, cause: str) -> None:
    sim, a, _ = pair()
    sim.run(until_ms=5_000)
    outcomes = _job_outcomes(a)
    assert a.port.transmit((b"\x01x",), True) is None
    sim.run(until_ms=sim.now_ms + 700)
    assert a.controller.radio.keyed and (not on_the_modem() or sounding(a))
    CAUSES[cause](a.controller)
    assert not a.controller.radio.keyed
    if on_the_modem():  # the sound stopped in the same moment, and the transport knows
        assert not sounding(a) and outcomes == [False]
    sim.run(until_ms=sim.now_ms + 20_000)
    assert outcomes == [False]


def test_after_the_operators_stop_nothing_is_sent_until_the_recovery(stations: None) -> None:
    # Decision 0096, whatever the transport repeats meanwhile.
    sim, a, _ = pair()
    sim.run(until_ms=130_000)
    key = a.runtime.connect(B, (IM.app,))
    while a.runtime.sessions[key].state.phase is not Phase.CONNECTED:
        sim.run(until_ms=sim.now_ms + 1_000)
        assert sim.now_ms < 300_000
    while not (links := a.runtime.channels_to(B, IM.app)):
        sim.run(until_ms=sim.now_ms + 1_000)
    assert a.runtime.send_record(key, links[0].channel, b"x" * 300) is not None
    radio = a.controller.radio
    assert isinstance(radio, SimRadio)
    while not radio.keyed:
        sim.run(until_ms=sim.now_ms + 100)
    run_now(a.controller.emergency_stop())
    count = radio.keyed_count
    sim.run(until_ms=sim.now_ms + 120_000)
    assert radio.keyed_count == count and not radio.keyed
    refusals = [what for _, what in a.runtime.log if what == "radio refused: inhibited"]
    assert len(refusals) > 10  # it had something to repeat, and asked
    assert run_now(a.controller.recovered()) is False  # the gateway does not lift it
    assert run_now(a.controller.recover()) == "ok"
    sim.run(until_ms=sim.now_ms + 60_000)
    assert radio.keyed_count > count


class CutWhileKeying(SimRadio):
    """The grant ends while its key command is out; the command keys the radio late."""

    controller: TxController | None = None

    async def key(self) -> None:
        assert self.controller is not None
        self.controller._watchdog(self.controller._grant)  # type: ignore[arg-type]
        await SimRadio.key(self)


def test_no_sound_is_played_after_a_late_key(stations: None) -> None:
    sim, radio = Simulation(1), CutWhileKeying()
    a = runtime_station(sim, cfg(A), radio=radio)
    radio.controller = a.controller
    a.runtime.start()
    sim.run(until_ms=5_000)
    jobs: list[TxJob] = []

    async def submit(job: TxJob) -> int:
        jobs.append(job)
        return len(jobs)

    a.adapter.submit = submit  # type: ignore[method-assign]
    assert a.port.transmit((b"\x01x",), True) == ("key_timeout", None)
    assert not jobs and radio.keyed_count == 1 and not radio.keyed
    assert a.controller.inhibited == "ptt_unverified" and a.controller.idle
