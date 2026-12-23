<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0118 A partial ACK reports every part held

- Task: before T7.7
- Status: accepted
- Wire impact: none. The format of RECORD\_ACK and its meaning (spec 7.4) are unchanged; only which
  of the allowed base indexes the receiver chooses

## The defect

A PARTIAL entry started at the first missing fragment, rounded down to a multiple of 8 (0038 point 2).
Spec 7.4 lets a sender count only the bits that are set, so nothing told it about the fragments before
the base. As long as an earlier RECORD\_ACK had reported them, that did no harm. When that one was lost,
the sender sent them all again, although the receiver held them. No record was lost or delivered twice;
the airtime was wasted.

## Decision

1. **The entry ends at the last fragment held and starts as early as 256 fragments allow:** at 0 for every
   record whose last fragment held is below 256, and never after the first gap. One RECORD\_ACK
   that arrives then makes up for all the earlier ones.
2. **It is no longer than that.** Before, the bitmap went on to the end of the record. For a record that has
   only begun it is now shorter, and for one that is nearly complete it is longer, by at most 31 bytes.
3. **Longer records keep a remainder of the defect.** When a gap lies more than 256 fragments before the last
   one held, the entry starts at the gap as before. With the MTU of Pyrsos-DATAC 256 fragments are
   about 26 kB.

## Measured

One record each way, or one record one way, between two whole stations on Pyrsos-DATAC in simulation, means
of the first 8 seeds. "Held again" counts fragments that arrived although the receiver held them. Every
record was accepted.

| Transfer | Time before | Time now | Held again, before | Now |
| --- | --: | --: | --: | --: |
| 2 kB each way, robust mode, 18 dB | 336 s | 297 s | 6.9 | 1.8 |
| 4 kB one way, two paths, 5 dB | 255 s | 229 s | 9.5 | 0.4 |
| 4 kB each way, two paths, 5 dB | 436 s | 436 s | 6.9 | 0 |

Single runs vary more than these means: with the same seed a transfer took between 118 s less and 114 s
more, since every other burst moves the later ones to another part of the fading. Records of up to 8
fragments, about 800 bytes there, are not affected.

The record scenario passed over 1,000 seeds.
The twelve stations of the many-station scenario, 40 seeds with and without QSY, gave the same results before
and after: their records are short.
