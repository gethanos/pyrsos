<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0144 M7 closes

- Task: T7.11
- Status: accepted
- Wire impact: none

## Context

The gate of M7 is that of spec 15.2: one registered profile passes K04 and K05 in a Watterson simulation. Pyrsos-DATAC is
registered as `0x0001` (decision 0142) and passes both. Two parts of the milestone's work lie outside the gate and are open.

| Part | Result |
| --- | --- |
| K04 and K05 on the registered profile, over fading paths | Met |
| Hardware session (T7.10) | Done for levels, faults during a transmission and processor time; a separate receiver near the antenna decoded the calls ([record](../radios/xiegu-g90.md)). Open: the spectrum, PTT timing, Stop during the longest transmission, and the measurements on Windows of decision 0095 point 3 |
| Reliability of many stations (decision 0106 point 2) | With QSY at least 99% of all records are accepted. Not met: the same in 99% of the single runs, every pair connected within 10 minutes in 99% of them, and all of it without QSY ([report](../reports/m7-many-stations.md)) |

## Decisions

1. **M7 is closed.** The conformance gate enforces it from now on, K05 included.
2. **The open parts of T7.10 stay open.** They are done with the next session on the radio, and before the field tests of M8.
3. **The targets of decision 0106 stay,** and are measured again when real traffic can be.
4. **Release 0.3.0 follows,** for Linux and marked experimental. A station with a real radio on Windows comes in the release after it.
