<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0136 Short bursts for calls, beacons and acknowledgements

- Task: T7.14
- Status: accepted
- Wire impact: two more modes in Pyrsos-DATAC. No Pyrsos frame and no block format changed

## Context

Every control frame of Pyrsos-DATAC took a DATAC3 burst of 3.41 s, whatever its size. An acknowledgement of
some 20 bytes filled a sixth of it. On a shared calling frequency that airtime decides how many stations fit. The
runs of T7.7 did not reach the reliability target of decision 0106.

A station hears only the modes it listens for. So the modes for calling have to be there before the first version that
is released for use on the air: later they would split the stations into those that hear them and those that don't.

## Decisions

1. **C54 and C30 join the profile,** as modes 4 and 5: 54 bytes in 2.53 s and 30 bytes in 1.43 s, on the carriers of
   DATAC3 (settings in 0135 point 7). The numbers 2 and 3 are kept for the narrow mode of T7.15.
2. **The robust mode stays DATAC3,** the only one of them that holds a frame of the MTU. C54 and C30 stand for it, as
   spec 11.2 permits a documented equivalent at least as reliable; the specification is not changed. The profile
   gives the figures.
3. **The shortest burst that holds it.** The adapter counts the frames of a robust burst and the rate items that are due to
   go with them, and takes C30, C54 or DATAC3. The transport does not know of it and packs frames as before. Its timers
   still allow for the longest robust burst, 3.46 s with PTT on.
4. **The mode a burst was reserved for is the mode it goes in.** The time is reserved before the radio is keyed, and the
   watchdog ends the transmission after it. A rate item or a change of mode that arrives in between waits for the next burst.
5. **The rate control knows two modes, as before.** A block in a short burst counts as one in the robust mode, and a rate
   item that names mode 4 or 5 makes its block invalid.
6. **Every receiver listens for all four modes, always.** Each has a preamble of its own (0135 point 8), so a burst of one
   does not occupy the receivers of the others.
7. **The model of 0123 has the figures of the four modes,** measured with the same tool.
   It also has the delays of the busy detector since 0113 was changed, measured in the same way; before, it drew
   30 to 100 ms for every burst.

## Results

**Alone,** on the bench of 0111, over two paths 2 ms apart with a spread of 0.7 Hz, 300 bursts for each figure, received:

| | -4 dB | -2 dB | 0 dB | 2 dB |
| --- | --: | --: | --: | --: |
| DATAC3 | 6% | 36% | 73% | 92% |
| C54 | 19% | 54% | 79% | 92% |
| C30 | 24% | 53% | 75% | 93% |

**Twelve stations,** the scenario of 0105, by the model, on the same 500 seeds, records accepted:

| | Without QSY | With QSY |
| --- | --: | --: |
| Steady paths, before | 79.5% | 97.1% |
| Steady paths, with the short bursts | 91.2% | 99.8% |
| Fading paths, before | 66.6% | 94.4% |
| Fading paths, with the short bursts | 83.7% | 99.4% |

No run broke a correctness check. An accepted record took 13.0 s of airtime in place of 21.5 s on steady paths with
QSY. Against 0106: with QSY the 99% of all records is met, and the 99% of the single runs is not (96.0 and 92.8%).
Without QSY neither is. The details are in the [report](../reports/m7-many-stations.md).

## Limits

- All of this is simulation. Neither short burst has been sent by a radio.
- A payload that repeats one byte can make C30's receiver report a failed burst while a DATAC3 burst passes. The
  burst itself is received. It was seen twice in 24 bursts made for it.
- The processor time of four modes on a Raspberry Pi is not measured. On a 2.1 GHz x86-64 server six receivers
  take 5% of one core (0135).
- The transport's timers were not tuned to the shorter bursts.
