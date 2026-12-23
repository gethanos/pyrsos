<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0116 Rate control on the first link profile

- Task: T7.5
- Status: accepted
- Wire impact: one link control item removed from the experimental profile 0x8002; no Pyrsos frame
  changed

## Decisions

1. **Rate items ride on robust blocks that are sent anyway,** next to a frame of their session. A change of
   mode costs no burst, the modem never needs the channel for itself, and an item of another pair
   is told by its missing session.
2. **RATE_ACCEPT is removed.** The sender's first block in the new mode says the same. As a block of its
   own it takes 3.4 s and carries nothing else, since a full frame leaves no room for it. In a
   simple model of a transfer with one change, leaving it out saves 8 to 12% of the time for 1 kB
   and 1 to 3% for 20 kB.
3. **The way up is decided by the average of the last blocks,** not by each of them: with fading, single
   estimates vary by several decibels, and a rule that needs every block to be good never went up at 10 dB.
4. **The way down is decided by lost blocks,** never by the ratio. Only blocks that arrive have an estimate,
   and it looks good while most are lost.
5. **A block lost in a collision does not count.** The adapter knows a collision by a second receiver, in
   either mode, that is in a burst at the same time. The slower mode needs three times as long for the
   same data, so changing to it under collisions adds to them. The transport's own answer to a
   crowded channel, which is to send less (decision 0107), counts every loss as before.
6. **The sender also goes back by itself,** after 3 blocks without an answer. It cannot know why there is
   none. With 2 blocks it went back too often on a crowded channel.
7. **The station says what a frame is** (`LinkFrame`): its session, whether it is data, whether it polls, and
   whether the session has just lost its link. The adapter reads no Pyrsos frame.
8. **The permitted modes are set from outside** (`DatacAdapter.permit`), by the occupied band of each mode and
   the channel profile. T7.6 connects it to the station's channel.

## Measured

**What tells a collision from a bad channel.** DATAC1 bursts that did not decode, on the bench:

| Cause | A second burst was seen |
| --- | --: |
| Collision with a DATAC3 or DATAC1 burst of -6, 0 or +6 dB | 203 of 239 |
| Noise, and fading of two paths 2 ms apart, 0.7 Hz | 0 of 110 |

Only bursts of this profile's waveforms were tried as interference.

**The modem's estimate,** 100 bursts for each figure:

| True ratio, fading | 3 dB | 5 dB | 6 dB | 8 dB | 10 dB |
| --- | --: | --: | --: | --: | --: |
| DATAC1 bursts received | 37% | 83% | 93% | 99% | 100% |
| Estimate from DATAC1, mean | 3.0 | 3.7 | 4.2 | 5.4 | 6.6 |
| Estimate from DATAC3, mean | 0.9 | 2.0 | 2.6 | 3.6 | 4.3 |

**Two whole stations** on the bench, one run each, all records accepted:

| Transfer | Mode 0 only | With rate control |
| --- | --: | --: |
| 5 kB, 15 dB, no fading | 348 s | 204 s |
| 5 kB, 10 dB, fading | 348 s | 204 s |
| 5 kB, 5 dB, fading | 380 s | 292 s |
| 5 kB, 3 dB, fading | 380 s | 380 s, never went up |
| 3 kB each way at once, 12 dB, no fading | 462 s | 316 s |

**Many stations,** in the simulator with this profile's block sizes, burst lengths and measured success
rates: three pairs with records of 400 to 1,500 bytes and six more stations that only send beacons,
60 seeds, no correctness problem:

| Rule | Records accepted |
| --- | --: |
| Mode 0 only | 21% |
| The sender goes back after 2 blocks | 30% |
| After 3 | 33% |
| After 4 | 32% |

These compare the rules. They are not a forecast for the profile: the timers are still those of
Pyrsos-SIM, and the simulator's delays are longer than the modem's. T7.7 measures that.

## Limits

- Nobody can tell whose burst did not decode. Bursts of other pairs that fail without a collision
  count for a station's own sessions as well, and can send them back to mode 0 early.
- About one collision in seven is not recognised and counts as a bad channel.
- A direction that carries only datagrams changes its mode only when its receiver has something to send.
- Nothing here was measured on a radio.
