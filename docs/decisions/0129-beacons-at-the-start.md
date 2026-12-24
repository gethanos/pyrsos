<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0129 Beacons at the start

- Task: T7.7
- Status: accepted
- Wire impact: none

## Decisions

1. **T\_b is the beacon's own airtime.** A station reckons its beacon interval (spec 6.2) with the airtime of its
   BEACON on its link profile, 3.46 s on Pyrsos-DATAC. It used 2.0 s, the value of the simulation in spec 16.1, which
   stays the least it uses.
2. **A beacon that comes due too soon waits.** A station that has heard more stations since its last beacon does not
   send the next one before three quarters of the interval for the stations it knows now. It waits for at
   most four fifths of the TTL its last beacon advertised, so its presence does not run out meanwhile.
3. **After its first beacon a station reckons with at least twelve stations if it has heard any.** The start-up
   silence tells it little about how many there are. From its second beacon on it counts those it hears. A station that
   has heard nobody keeps its own pace.
4. **The first beacon advertises a TTL for at least twelve stations,** because of the longer wait. A station that goes
   away after one beacon therefore counts as recent for longer: 35 minutes on Pyrsos-DATAC.
5. **The target of 5% stays,** and so does the first beacon, which goes out within one interval after the silence. To
   delay it as well made stations find each other much later.

## Measured

A hundred seeds of the twelve stations of decision 0105 without QSY, over 30 minutes, with a model of
Pyrsos-DATAC's airtimes and collisions. Every column includes point 1; "after" adds points 2 to 4. The
model is not part of this change.

| | Steady, before | Steady, after | Fading, before | Fading, after |
| --- | --: | --: | --: | --: |
| Beacon airtime as a station hears it, first 10 minutes | 11.5% | 4.2% | 11.7% | 4.4% |
| The same, all 30 minutes | 7.7% | 5.2% | 7.8% | 5.4% |
| Time until a station is discovered, median | 86 s | 83 s | 122 s | 220 s |
| The same, 90th percentile | 880 s | 1449 s | 1141 s | 1660 s |
| Records accepted | 80.0% | 80.8% | 66.2% | 69.2% |

Two to eight stations that hear each other are discovered as fast as before, together or as a newcomer, and use less
airtime in the first 10 minutes. With twenty, the first beacons alone take more than the target, and it was
9.8% instead of 17.2%. A station whose first beacon was lost is discovered later than before, which happens
most with many stations on a fading channel. Any other frame of a station shows it too (spec 6.2). None of this was
measured on the air.
