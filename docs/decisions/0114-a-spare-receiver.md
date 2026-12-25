<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0114 A spare receiver for a burst that starts during another

- Task: T7.4
- Status: accepted
- Wire impact: none

## Context

The modem's receiver keeps to the burst it has found and misses any that starts meanwhile, however
strong (decision 0113). On a shared frequency, stations that cannot hear each other do overlap.

## Decision

Each mode has one receiver that runs all the time. When it finds a burst, a spare one starts and
looks for the next; it is closed once neither has been in a burst for a second. There are never more
than two for a mode. A burst that both receive is reported once: two results less than half a burst
apart, with the same bytes, or a failure after a success, are one burst.

The first receiver is never closed or changed, so whatever it would receive alone is received. An
earlier form that went on with the spare instead received fewer bursts near the limit.

## Measured on the bench

Bursts received that start during another one of 5 dB, of 20 for each figure. One receiver alone
gets none of them without fading, and 0 to 2 of 20 with it (two paths 2 ms apart, 0.7 Hz).

| Starts later by | 0.1 s | 0.2 s | 0.3 s | 0.4 s | 1 s | 2 s | 3 s |
| --- | --: | --: | --: | --: | --: | --: | --: |
| DATAC3, 6 dB stronger | 0 | 0 | 1 | 20 | 20 | not measured | 20 |
| DATAC3, 6 dB stronger, fading | not measured | not measured | not measured | 9 | 13 | not measured | 19 |
| DATAC3, 12 dB stronger, fading | not measured | not measured | not measured | 20 | 19 | not measured | 20 |
| DATAC1, 6 dB stronger | not measured | 8 | 19 | 20 | not measured | 20 | not measured |

**Without collisions,** 1,200 bursts in fading, 300 each at 0 and 6 dB (DATAC3) and 5 and 11 dB
(DATAC1): every burst that one receiver got was received, 3 more were, and none twice.

**Cost.** Opening a receiver takes 0.4 ms and about 0.4 MiB. With bursts almost without pause,
receiving a mode took 3.6 to 4.7% of one core with the spare and 1.2 to 2.2% without, on an x86
server. Memory and processor use on a Raspberry Pi are not measured (T7.10).

## Limits

- The first receiver needs about 0.4 s to find a burst, and the spare starts only then. A stronger
  burst that starts within those 0.4 s is mostly lost; DATAC1 is better off than DATAC3.
- The earlier, weaker burst is lost as before, and so are both of two about equally strong.
- The many-station simulator does not know this behaviour yet. T7.7 brings it in, and compares the
  stations with and without the spare. *Corrected in 0123: it is brought in with the spare; without it nothing was
  measured.*
