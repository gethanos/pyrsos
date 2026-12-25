<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0123 Many stations with a real modem's times

- Task: T7.7
- Status: accepted
- Wire impact: none

## Context

The twelve stations of M6 ran on Pyrsos-SIM, with short bursts, one rule for collisions and a busy detector
that inherits the delay of the path. A run with Pyrsos-DATAC and its sound takes over half an hour of
computing. That is enough to check something, and too slow for hundreds of runs.

## Decisions

1. **A model of the modem, not of the station.** `sim/modemmodel.py` is the real adapter with its queue, its choice
   of modes and its events, in the real station. Only what the sound decides is drawn: whether a burst
   arrives, the modem's estimate of its ratio, and when a busy channel is noticed and reported clear.
2. **The figures are measured, not chosen.** `tools/modem_figures.py` sends bursts through the audio channel to the
   modem's receivers and writes the counts to `tests/data/datac-figures.json`: each mode alone over the
   signal-to-noise ratio, and two bursts that overlap, over their modes, the difference of their strength and of their
   start, on a steady and on a fading path. The spare receiver of 0114 is in them.
3. **Interferers add up.** Where several bursts overlap one, those that sound at the same time count with the sum of
   their power.
4. **The delay of a path is the path's.** The scenarios of M3 to M6 delay every path by up to 1.1 s, which stood for
   the time a modem takes to notice a burst. A station with Pyrsos-DATAC brings its own time. With that modem or its
   model the scenarios use 1 to 20 ms.
5. **The floor after a POLL follows the link profile:** 1.5 s and a robust burst, 4.96 s on Pyrsos-DATAC. It was 4.0 s,
   which is unchanged on Pyrsos-SIM. With twelve stations it makes no difference that can be measured; it is there so that
   a station does not send over the answer it asked for.
6. **The adapter contract gets no field for the delay of a busy detector.** The delay matters: with a detector that
   takes 330 to 550 ms in place of 30 to 100 ms, twelve stations without QSY deliver 68% of their records and not 81%.
   But the transport can do nothing useful with it. A random backoff of up to 4 s in place of 2 s gave 67%,
   and with the faster detector 4 and 8 s were worse than 2 s and 1 s no better beyond chance. A better detector is the adapter's work.
7. **QSY\_COMMIT keeps its spacing** (0103 point 8). Repeats 6, 8 or 10 s apart in place of 15 s shorten the move and
   changed neither the moves that succeed nor the records accepted by more than chance.
8. **The provisional numbers of Pyrsos-DATAC stay:** the initial ACK timeout of 10 s (7, 14 and 18 s tried) and the
   upshift at 2.5 dB (1 and 4 dB tried). None did better beyond chance.
9. **Pyrsos-DATAC reports no quality class.** The class is one for the whole station, and it pauses its data. A
   weak burst of one peer would hold back what the station has for another. The rate control already looks at each
   session by itself. Reporting it changed nothing in the runs.

The results are in the [report](../reports/m7-many-stations.md). *Changed in 0136: the model draws the busy detector's
delays from measured ones, and has the figures of four modes. Changed in 0138: they are measured with a band filter and a limiter
before the receivers.*
