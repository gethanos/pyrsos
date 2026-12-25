<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# M7 report: many stations with a real modem's times

- Task: T7.7
- Code measured: `main` 5597e41 with the changes of decision 0123
- Link profile: Pyrsos-DATAC (0x8002), by the model of decision 0123; nothing here is measured on hardware
- Repeated with the short bursts of decision 0136: [the last section](#with-the-short-bursts-decision-0136). The sections before it
  are from before them

## Summary

The twelve stations of the [M6 report](m6-performance.md) were run again with the airtimes, collisions, speeds and
busy detection measured on the modem. Correctness held in all 3,000 runs. The reliability targets of decision 0106
are not met: with QSY, 97.4% of the records are accepted on steady paths and 95.4% on fading ones, the target
being 99%. Without QSY it is 80.2% and 68.6%. Beacons stay within 5% on average with QSY, and slightly above without it.

## Scenario and method

The scenario is that of decisions 0105 and 0108, described in the M6 report: six pairs, five records each way in 25
minutes. What differs is the modem and the path's delay of 1 to 20 ms (decision 0123 point 4). On the fading path,
each direction has two paths 2 ms apart with a Doppler spread of 0.7 Hz. Seeds 1 to 500 were run in each
configuration, against 2,000 in M6.

"Asked again" is a variant: every 2 minutes, a session that is still on the calling frequency is asked to move again,
as an operator would. The protocol does not do that by itself (spec 12.5).

## Results

| | Steady, without QSY | Steady, QSY | Steady, asked again | Fading, without QSY | Fading, QSY | Fading, asked again |
| --- | --: | --: | --: | --: | --: | --: |
| Runs with a correctness violation | 0 | 0 | 0 | 0 | 0 | 0 |
| Delivery ratio | 80.2% | 97.4% | 98.5% | 68.6% | 95.4% | 97.5% |
| Runs with every record accepted | 6.6% | 76.6% | 78.4% | 0.8% | 61.8% | 68.6% |
| Runs with every pair connected within 10 min | 84.6% | 91.6% | 93.6% | 73.0% | 84.6% | 83.6% |
| Pairs connected within 10 min | 97.1% | 98.5% | 98.9% | 95.0% | 97.0% | 97.0% |
| Records accepted within 5 min | 64.6% | 92.3% | 94.1% | 49.1% | 87.0% | 90.5% |
| Latency, 50th / 90th / 99th percentile | 83 / 471 / 945 s | 16 / 187 / 610 s | 16 / 164 / 560 s | 136 / 599 / 1058 s | 18 / 272 / 725 s | 16 / 231 / 642 s |
| Airtime per accepted record | 31.8 s | 21.6 s | 21.2 s | 40.2 s | 23.5 s | 22.7 s |
| Bursts on the calling frequency | 214,351 | 103,116 | 79,562 | 232,563 | 121,121 | 91,242 |
| Beacon airtime as a station hears it, mean / 90th percentile | 5.3 / 6.3% | 2.7 / 4.2% | 1.5 / 2.1% | 5.5 / 6.7% | 3.0 / 4.8% | 1.7 / 2.5% |

A run has 60 records, so it reaches 99% only when every record is accepted.

| QSY, as its initiator sees it | Steady, QSY | Steady, asked again | Fading, QSY | Fading, asked again |
| --- | --: | --: | --: | --: |
| Moved | 2,209 | 2,979 | 2,032 | 2,950 |
| No answer to the proposal, session stayed | 279 | 801 | 373 | 1,171 |
| Rendezvous failed, session went into recovery | 68 | 104 | 86 | 144 |
| Refused | 0 | 88 | 0 | 113 |
| Interruption of a successful move, 50th / 90th percentile | 92 / 134 s | 91 / 136 s | 92 / 143 s | 92 / 145 s |

| Records not accepted | Steady, without QSY | Steady, QSY | Fading, without QSY | Fading, QSY |
| --- | --: | --: | --: | --: |
| In total, of 30,000 | 5,939 | 792 | 9,415 | 1,376 |
| Delivery unknown: sent, no last answer | 53.5% | 48.5% | 54.2% | 46.9% |
| Not sent before the close | 25.7% | 22.2% | 28.1% | 22.4% |
| Refused, may be sent again (0x84) | 18.8% | 19.8% | 15.6% | 21.4% |
| Never started before the close | 1.0% | 8.3% | 1.4% | 8.9% |
| Accepted after the close | 1.0% | 1.1% | 0.7% | 0.4% |

The reason 0x84 was looked at in 32 runs. In each case the receiver had held some fragments of a record for 300 s and
no more had come (spec 7.3).

## Against decision 0106

1. **Correctness:** met.
2. **Reliability:** not met in any configuration. The closest is QSY on steady paths, 1.6 points below the delivery
   target. The targets stay.
3. **QSY effectiveness:** met on both paths. On steady paths QSY is better on 448 seeds, equal on 36 and worse on 16
   (at worst 22 records fewer); on fading ones better on 479, equal on 4 and worse on 17 (at worst 10).

**Beacon occupancy** (spec 15.2) is within its target on average with QSY: 3% of the stations hear more than 5% on
steady paths and 6% on fading ones. Without QSY the average is 5.3 and 5.5%, and more than half of the stations hear
more than 5%. In the first minutes, when nobody knows how many stations there are, it is decision 0129 that keeps it down.

## The open issues of M6

| Issue | Outcome |
| --- | --- |
| 1. Answers under contention | Measured again: about half of the records lost. Carried on. The protocol is not changed: the first remedy is to leave the shared frequency, and QSY removes about seven of eight losses on steady paths and six of seven on fading ones |
| 2. Connecting under contention | Measured again: 97.1% of the pairs connect within 10 minutes without QSY on steady paths. Carried on |
| 3. Records still queued at the close | About a fifth to a quarter of the records lost. Partly the scenario's own deadline. No change |
| 4. COMMIT timing | Decided: the spacing stays (decision 0123 point 7) |
| 5. Leaving a busy calling frequency | Decided: no second attempt by the protocol (spec 12.5). The operator asks again, which brings 1.1 points on steady paths and 2.1 on fading ones |
| 6. Sessions one side has closed | Does not depend on the modem; not measured again. Carried on |
| 7. Beacon occupancy | Decided in 0129: the airtime of the real beacon, and a careful start |

## Is the model to be trusted?

Its figures come from the modem's own receivers, and a test compares it with the sound: for the same bursts, frames
are reported within 60 ms of each other, a busy channel within 120 ms and a clear one within 400 ms.

A whole run with sound takes one to two hours. One was made, seed 1 with QSY on steady paths: no correctness
violation, all six pairs connected within 10 minutes, five moves, and 55 of 60 records accepted. The model has 59
accepted and four moves on that seed. One run shows that nothing is badly wrong; it does not confirm the model's ratios.

## Limits

- Everything here is simulation, with one topology model, one traffic mix and one noise model. A radio's AGC and
  filters are not in it.
- The comparisons of decision 0123 used 100 seeds. The standard error of a delivery ratio is then 0.5 to 1.2 points
  with QSY and 1.5 to 1.8 without it, so only large differences show.
- How often the sound of a burst is noticed late, and how often noise is taken for a signal, come from decision 0113 and
  are drawn evenly; false alarms are left out.
  *Added after decision 0113's change of the thresholds to 10 and 7 dB: with the delays measured for them, and the
  same 300 seeds, 97.1% are accepted with QSY on steady paths and 94.2% on fading ones, against 97.2% and 95.8% with the
  delays used here; without QSY 80.5% and 67.0%, against 80.8% and 69.7%.*
- The diagnostic scripts behind these tables are not in the repository.

## With the short bursts (decision 0136)

The runs were repeated with C54 and C30 in the profile, on seeds 1 to 500, and once more without them on the same
code and seeds, both with the busy detector as it is since the change of decision 0113. So this table's "before" differs a little
from the results above.

| | Steady, without QSY | Steady, QSY | Steady, asked again | Fading, without QSY | Fading, QSY | Fading, asked again |
| --- | --: | --: | --: | --: | --: | --: |
| Runs with a correctness violation | 0 | 0 | 0 | 0 | 0 | 0 |
| **Delivery ratio** | **91.2%** | **99.8%** | **99.9%** | **83.7%** | **99.4%** | **99.8%** |
| Delivery ratio before | 79.5% | 97.1% | 98.0% | 66.6% | 94.4% | 97.8% |
| Runs with every record accepted | 19.8% | 96.0% | 98.0% | 7.8% | 92.8% | 95.8% |
| Runs with every pair connected within 10 min | 95.0% | 98.6% | 99.6% | 93.4% | 98.2% | 99.6% |
| Pairs connected within 10 min | 99.1% | 99.8% | 99.9% | 98.8% | 99.7% | 99.9% |
| Records accepted within 5 min | 81.9% | 99.1% | 99.3% | 69.7% | 98.1% | 98.8% |
| Latency, 50th / 90th / 99th percentile | 39 / 304 / 767 s | 14 / 46 / 251 s | 13 / 44 / 234 s | 66 / 423 / 861 s | 14 / 71 / 334 s | 14 / 64 / 301 s |
| Airtime per accepted record | 19.9 s | 13.0 s | 12.9 s | 24.2 s | 13.7 s | 13.4 s |
| Airtime per accepted record before | 32.3 s | 21.5 s | 21.5 s | 41.9 s | 24.3 s | 23.0 s |
| Bursts on the calling frequency | 201,662 | 66,232 | 56,138 | 222,367 | 77,080 | 61,933 |
| Beacon airtime as a station hears it, mean / 90th percentile | 3.8 / 4.5% | 1.1 / 2.2% | 0.6 / 0.8% | 3.8 / 4.6% | 1.3 / 2.5% | 0.6 / 0.9% |

| QSY, as its initiator sees it | Steady, QSY | Fading, QSY |
| --- | --: | --: |
| Moved | 2,726 | 2,619 |
| No answer to the proposal, session stayed | 75 | 112 |
| Rendezvous failed, session went into recovery | 12 | 29 |
| Interruption of a successful move, 50th / 90th percentile | 77 / 102 s | 78 / 111 s |

**Against decision 0106:**

1. **Correctness:** met.
2. **Reliability:** with QSY, at least 99% of all records are accepted, on both paths. The rest of the criterion is not met: it asks
   the same of 99% of the single runs (96.0 and 92.8% here), every pair connected within 10 minutes in 99% of the runs
   (98.6 and 98.2%), and all of it without QSY too. The targets stay.
3. **QSY effectiveness:** met. No seed is worse with QSY on steady paths, and 4 of 500 are on fading ones (at worst 10 records
   fewer).

**Beacon occupancy** is within its target on average in every configuration. Without QSY 2 to 3% of the stations hear more than 5%.

*Added with decision 0138: with the band filter and the limiter before the receivers, and the model's figures measured with
them, 91.6 and 99.89% of the records are accepted on steady paths without and with QSY, and 84.6 and 99.4% on fading ones, on seeds 1 to
300; without the two steps, on the same seeds, 92.0, 99.95, 85.1 and 99.6%. The model has no static and no signals of others.*
