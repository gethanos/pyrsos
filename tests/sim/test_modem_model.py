# SPDX-License-Identifier: AGPL-3.0-or-later
"""The model of the modem against the modem with its sound, and twelve stations on it
(T7.7; decision 0123). PYRSOS_MODEL_SEEDS runs of twelve stations each, 2 in CI."""

import json
import os
import random

import pytest

pytest.importorskip("numpy")

from pyrsos.adapters.datac import profile
from pyrsos.link_api import AdapterEvent, Health, HealthEvent, RxFrame
from pyrsos.sim import PathModel, Simulation
from pyrsos.sim.modemmodel import MODES, ModemFigures
from tests.codec2 import needs_codec2
from tests.datac_figures import FADING, FILE, STEADY
from tests.scenarios_many import run
from tests.sim.test_runtime_in_simulation import A, B, cfg
from tests.sim_runtime import runtime_station, the_modem
from tools.modem_figures import SENSED_TRIALS, cells, measure

SEEDS = int(os.environ.get("PYRSOS_MODEL_SEEDS", "2"))
ROBUST, FAST = 0, 1


def test_the_file_has_every_measurement() -> None:
    found = json.loads(FILE.read_text())
    assert list(found) and set(found) == {name for name, _ in cells()}
    for name, count in found.items():
        if name.startswith("sensed"):
            assert len(count) == SENSED_TRIALS[name[7] == "1"] and min(count) >= 0
        else:
            assert 0 <= count[1] <= count[0]


@needs_codec2
def test_a_measurement_can_be_repeated() -> None:
    # The bench is the same for the same seed, so the file belongs to this modem.
    from pyrsos.adapters.datac.codec2 import Codec2

    found, jobs, library = json.loads(FILE.read_text()), dict(cells()), Codec2()
    for name in (
        "alone 0 0 -4",
        "overlapped 0 0 1 3 1600",
        "overlapped 0 0 0 6 200",
        "sensed 0 0 12",
    ):
        assert measure(library, name, jobs[name]) == found[name], name


@pytest.mark.parametrize("figures", [STEADY, FADING], ids=["steady", "fading"])
def test_what_the_figures_say(figures: ModemFigures) -> None:
    # A strong burst alone arrives. Far below the noise the short ones sometimes do, the
    # longer ones hardly ever; the faster mode needs more.
    for mode in MODES:
        assert figures.alone(mode, 20.0) == 1.0 and figures.alone(mode, -6.0) < 0.5
    assert figures.alone(ROBUST, -6.0) < 0.05 and figures.alone(FAST, -6.0) < 0.05
    assert figures.alone(ROBUST, 1.0) > figures.alone(FAST, 1.0)
    # Of two that overlap the much stronger one arrives, and the much weaker one never.
    for modes in figures.against:
        assert figures.overlapped(modes, -1_600, 12.0) > 0.8
        assert figures.overlapped(modes, 0, -12.0) == 0.0
    # Except a burst that starts just after another of its mode: hardly any of those do.
    assert figures.overlapped((ROBUST, ROBUST), 200, 12.0) < 0.1


@pytest.mark.parametrize("figures", [STEADY, FADING], ids=["steady", "fading"])
def test_a_weak_burst_is_noticed_later(figures: ModemFigures) -> None:
    # The detector of decision 0113 waits for a strong signal; below it the receivers notice.
    def average(mode: int, ratio_db: float) -> float:
        rng = random.Random(1)
        return sum(figures.sensed(mode, ratio_db, rng) for _ in range(200)) / 200

    for mode in MODES:
        assert average(mode, 25.0) < 150 < average(mode, 2.0)


@pytest.mark.parametrize("figures", [STEADY, FADING], ids=["steady", "fading"])
def test_a_short_burst_is_at_least_as_reliable_as_the_robust_mode(figures: ModemFigures) -> None:
    # What spec 11.2 asks of an equivalent of the robust mode (decision 0136).
    for mode in profile.ROBUST_BURSTS:
        assert sum(figures.received[mode]) >= sum(figures.received[ROBUST]), mode


def heard(sound: bool) -> tuple[list[tuple[int, bool]], list[tuple[int, bytes]]]:
    """What station B reports while A sends three bursts: when the channel became busy
    and clear, and the frames, in ms after the start of the run."""
    with the_modem() if sound else the_modem(figures=STEADY):
        sim = Simulation(1, PathModel(loss=0.0, snr_db=12.0))
        a, b = runtime_station(sim, cfg(A)), runtime_station(sim, cfg(B))
    a.runtime.start()
    b.runtime.start()
    busy: list[tuple[int, bool]] = []
    frames: list[tuple[int, bytes]] = []
    passed_on = b.adapter.listener  # type: ignore[attr-defined]

    def on_event(event: AdapterEvent) -> None:
        if isinstance(event, HealthEvent):
            busy.append((sim.now_ms, event.health is Health.BUSY))
        elif isinstance(event, RxFrame):
            frames.append((sim.now_ms, event.data))
        passed_on(event)

    b.adapter.listener = on_event  # type: ignore[attr-defined]
    for n in range(3):
        sim.run(until_ms=10_000 * (n + 1))
        assert a.port.transmit((bytes([1, n]),), True) is None
    sim.run(until_ms=45_000)
    return busy, frames


@needs_codec2
def test_the_model_keeps_the_times_of_the_sound() -> None:
    (busy, frames), (model_busy, model_frames) = heard(True), heard(False)
    assert [f for _, f in frames] == [f for _, f in model_frames] and len(frames) == 3
    assert [b for _, b in busy] == [b for _, b in model_busy]
    for (at, _), (model_at, _) in zip(frames, model_frames, strict=True):
        assert abs(at - model_at) <= 60
    for (at, is_busy), (model_at, _) in zip(busy, model_busy, strict=True):
        assert abs(at - model_at) <= (120 if is_busy else 400), (at, model_at, is_busy)


@pytest.mark.parametrize("qsy", [False, True], ids=["without QSY", "with QSY"])
@pytest.mark.parametrize("figures", [STEADY, FADING], ids=["steady", "fading"])
def test_twelve_stations_with_the_modems_times(figures: ModemFigures, qsy: bool) -> None:
    with the_modem(figures=figures):
        problems = [p for seed in range(1, SEEDS + 1) for p in run(seed, qsy)]
    assert problems == [], "\n".join(problems[:20])


def test_the_same_seed_gives_the_same_run() -> None:
    from tests.scenarios_many import Run

    def capture() -> str:
        with the_modem(figures=FADING):
            one = Run(3, True)
            one.run()
        return one.w.sim.capture.dumps()

    assert capture() == capture()
