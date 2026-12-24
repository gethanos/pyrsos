<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0129 Beacons at the start

- Task: T7.7
- Status: accepted
- Wire impact: none

## Decisions

1. **T\_b is the beacon's own airtime.** A station reckons its beacon interval (spec 6.2) with the airtime of its
   BEACON on its link profile, 3.46 s on Pyrsos-DATAC. It used 2.0 s, the value of the simulation in spec 16.1, which
   stays the least it uses.
