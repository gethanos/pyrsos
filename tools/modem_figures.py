# SPDX-License-Identifier: AGPL-3.0-or-later
"""Measures the figures of the modem's model on the audio bench (T7.7; decision 0123).

Bursts of the Pyrsos-DATAC modes go through the audio channel, the band filter and the
limiter to the modem's receivers: one at a time over a range of signal-to-noise ratios,
and two that overlap, over their order, their distance in time and the difference of
their strength. The adapter of a station that hears a burst says when its busy detector
notices it. Each is measured on a steady path and on one that fades (two paths 2 ms
apart, 0.7 Hz). The figures go to a file that ``pyrsos.sim.modemmodel`` reads.

    uv run python tools/modem_figures.py tests/data/datac-figures.json

It takes about three hours on two cores; ``--part I N`` does every N-th cell from the I-th.
``--check N`` measures N cells of the file again, chosen by ``--seed``, and fails if one
has other counts: the bench gives the same for the same seed.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from pyrsos.adapters.datac import profile
from pyrsos.adapters.datac.adapter import DatacAdapter
from pyrsos.adapters.datac.codec2 import SAMPLE_RATE, Codec2
from pyrsos.adapters.datac.frontend import FrontEnd
from pyrsos.adapters.datac.receiver import ModeReceiver
from pyrsos.gateway.txcontrol import run_now
from pyrsos.link_api import AdapterEvent, Health, HealthEvent
from pyrsos.sim.audio import AudioChannel, AudioPath, Multipath
from pyrsos.sim.audiobench import OUTPUT_LATENCY_MS, AudioBench
from pyrsos.sim.clock import StationClock
from pyrsos.sim.modemmodel import MODES, NEVER
from pyrsos.sim.runner import Simulation

FADES = Multipath(2.0, 0.7071)
RATIOS_DB = (-6, -4, -2, -1, 0, 1, 2, 3, 4, 5, 6, 8, 10, 15, 20, 30)
STRONGER_DB = (-12, -9, -6, -4, -3, -2, -1, 0, 1, 2, 3, 4, 6, 9, 12)
LATER_MS = (0, 200, 400, 800, 1600, 2600, 3300, 4100)
BLOCK = 400  # samples given to the receivers at a time
QUIET = 8_000  # samples before a burst
PER_MS = SAMPLE_RATE // 1_000
ALONE_TRIALS = {False: 40, True: 80}
PAIR_TRIALS = {False: 8, True: 16}
SENSED_DB = (0, 2, 5, 6, 8, 10, 12, 15, 20)
SENSED_TRIALS = {False: 30, True: 120}  # a deep fade at the start is rare
FIRST_DB = {False: 15.0, True: 12.0}  # the first burst's ratio when two overlap


def alone(library: Codec2, fading: bool, mode: int, ratio_db: int) -> list[Any]:
    """[bursts, received, mean estimate, its spread] at one ratio."""
    waveform = profile.MODES[mode].waveform
    trials = ALONE_TRIALS[fading]
    channel = AudioChannel(ratio_db * 7 + mode + 100 * fading + 1_000)
    channel.set_path("X", "R", AudioPath(ratio_db, FADES if fading else None))
    modem, receiver = library.modem(waveform), ModeReceiver(library, waveform)
    front = FrontEnd(waveform.bandwidth_hz)
    at, estimates = 0, []
    for trial in range(trials):
        block = random.Random(trial).randbytes(waveform.payload_bytes)
        start = at + QUIET
        channel.send("X", start, modem.modulate(block))
        end = start + modem.burst_samples + 6_000
        while at < end:
            for got in receiver.receive(front.hear(channel.listen("R", at, BLOCK))):
                if got.payload == block:
                    estimates.append(got.snr_db)
            at += BLOCK
        channel.forget_before(at)
    receiver.close()
    modem.close()
    if not estimates:
        return [trials, 0, None, None]
    mean, spread = statistics.mean(estimates), statistics.pstdev(estimates)
    return [trials, len(estimates), round(mean, 2), round(spread, 2)]


def overlapped(
    library: Codec2, fading: bool, first: int, second: int, stronger_db: int, later_ms: int
) -> list[int]:
    """[pairs, first received, second received]: the second burst is ``stronger_db``
    stronger than the first and starts ``later_ms`` after it."""
    counts = [PAIR_TRIALS[fading], 0, 0]
    for seed in range(counts[0]):
        draw = random.Random(f"{fading}:{first}:{second}:{stronger_db}:{later_ms}:{seed}")
        channel = AudioChannel(draw.randrange(1 << 16))
        sent = []
        for name, mode, ratio, start in (
            ("X", first, FIRST_DB[fading], 12_000),
            ("Y", second, FIRST_DB[fading] + stronger_db, 12_000 + later_ms * PER_MS),
        ):
            channel.set_path(name, "R", AudioPath(ratio, FADES if fading else None))
            modem = library.modem(profile.MODES[mode].waveform)
            block = draw.randbytes(profile.MODES[mode].waveform.payload_bytes)
            channel.send(name, start, modem.modulate(block))
            sent.append((block, start + modem.burst_samples))
            modem.close()
        waveforms = [profile.MODES[m].waveform for m in {first, second}]
        receivers = [(FrontEnd(w.bandwidth_hz), ModeReceiver(library, w)) for w in waveforms]
        heard: set[bytes] = set()
        for at in range(0, max(end for _, end in sent) + QUIET, BLOCK):
            sound = channel.listen("R", at, BLOCK)
            for front, receiver in receivers:
                found = receiver.receive(front.hear(sound))
                heard.update(got.payload for got in found if got.payload)
        for _, receiver in receivers:
            receiver.close()
        for i, (block, _) in enumerate(sent):
            counts[i + 1] += block in heard
    return counts


def noticed_after(library: Codec2, fading: bool, mode: int, ratio_db: int, seed: int) -> int:
    """How long after its start one burst was reported as a busy channel, in ms."""
    sim, channel = Simulation(seed), AudioChannel(seed)
    channel.set_path("X", "R", AudioPath(ratio_db, FADES if fading else None))
    bench, clock = AudioBench(sim, channel), StationClock(sim)
    device = bench.device("R", clock)
    adapter = DatacAdapter(
        clock, device, lambda call: sim.schedule(sim.now_ms, call), library=lambda: library
    )
    busy: list[int] = []

    def noted(event: AdapterEvent) -> None:
        if isinstance(event, HealthEvent) and event.health is Health.BUSY:
            busy.append(sim.now_ms)

    device.listener, adapter.listener = adapter, noted
    run_now(adapter.open(profile.PROFILE))
    modem = library.modem(profile.MODES[mode].waveform)
    block = random.Random(seed).randbytes(profile.MODES[mode].waveform.payload_bytes)
    sim.run(until_ms=8_000 + 37 * seed)  # the detector knows its noise floor by then
    start = sim.now_ms + OUTPUT_LATENCY_MS
    bench.carry("X", start, modem.modulate(block))
    modem.close()
    sim.run(until_ms=start + profile.MODES[mode].burst_ms)
    run_now(adapter.close())
    return next((at - start for at in busy if at >= start), NEVER)


def sensed(library: Codec2, fading: bool, mode: int, ratio_db: int) -> list[int]:
    seeds = range(1, SENSED_TRIALS[fading] + 1)
    return sorted(noticed_after(library, fading, mode, ratio_db, seed) for seed in seeds)


def cells() -> Iterator[tuple[str, tuple[int, ...]]]:
    """Every measurement: its name in the file and its arguments."""
    for fading in (0, 1):
        for mode in MODES:
            for ratio in RATIOS_DB:
                yield f"alone {fading} {mode} {ratio}", (fading, mode, ratio)
            for ratio in SENSED_DB:
                yield f"sensed {fading} {mode} {ratio}", (fading, mode, ratio)
        for first in MODES:
            for second in MODES:
                for later in LATER_MS:
                    if later < profile.MODES[first].burst_ms:
                        for stronger in STRONGER_DB:
                            args = (fading, first, second, stronger, later)
                            yield "overlapped " + " ".join(map(str, args)), args


def measure(library: Codec2, name: str, args: tuple[int, ...]) -> list[Any]:
    fading, *rest = args
    if name.startswith("alone"):
        return alone(library, bool(fading), *rest)
    if name.startswith("sensed"):
        return sensed(library, bool(fading), *rest)
    return overlapped(library, bool(fading), *rest)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("file", type=Path)
    parser.add_argument("--check", type=int, default=0, metavar="N")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--part", type=int, nargs=2, default=(0, 1), metavar=("I", "N"))
    options = parser.parse_args()
    library, jobs = Codec2(), dict(cells())
    if options.check:
        found = json.loads(options.file.read_text())
        chosen = random.Random(options.seed).sample(sorted(jobs), options.check)
        wrong = [n for n in chosen if measure(library, n, jobs[n]) != found[n]]
        print(f"{options.check} cells measured again, {len(wrong)} differ", *wrong, sep="\n  ")
        return 1 if wrong else 0
    part, parts = options.part
    found = {n: measure(library, n, a) for n, a in list(jobs.items())[part::parts]}
    lines = ",\n".join(f"{json.dumps(n)}: {json.dumps(c)}" for n, c in found.items())
    options.file.write_text("{\n" + lines + "\n}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
