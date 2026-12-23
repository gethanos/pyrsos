<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0115 Several frames in a burst

- Task: T7.5
- Status: accepted
- Wire impact: none; spec 11.1 allows several frames in a burst, and every link profile so far does

## Context

The station handed the modem one frame at a time. A burst has a fixed cost, and in Pyrsos-DATAC a fixed
length, so this wastes most of a faster burst:

| Frames of 124 bytes, for each second on the air | One in a burst | As many as fit |
| --- | --: | --: |
| DATAC3 | 291 bit/s | 291 bit/s |
| DATAC1 | 225 bit/s | 902 bit/s |

With one frame in a burst the faster mode is the slower one, and rate control has nothing to gain.

## Decisions

1. **A burst starts with the frame the scheduler picks** and goes on with the frames it picks next, while
   they fit. Priority and fairness between flows are those of the queue; a frame that does not
   fit ends the burst rather than letting a later one pass it.
2. **A burst ends with a frame that carries POLL.** The peer answers with what it holds when it reads the
   POLL, so anything after it would be missing from the answer.
3. **Frames that open, close, recover or move a session go alone,** as do discovery frames: they change
   what may follow them, and a QSY_COMMIT names a time that depends on its own burst. Records, their
   acknowledgements and cancellations, datagrams, probes and identification may share one.
4. **The mode is that of the first frame.** A robust burst may take data along where there is room, for
   example behind an acknowledgement. A burst in the data mode takes no control frame.
5. **The modem says what fits and how long it lasts** (`ModemAdapter.fits`), since it knows the mode. The
   simulated station had asked for the airtime of the robust mode in every case. A full burst in
   a faster mode then looked longer than a transmission may be, and was refused for good.
6. **A burst is dealt with as a whole.** Its frames are reported sent, or handed back, before the next
   burst may start, so that a POLL at its end gives the peer the floor. A burst that is refused goes back
   to the queue as it was.
7. **Another station's frames that arrive together count once** in the measure of a shared channel
   (decision 0107), as one burst.

## Measured in the simulator

Pyrsos-SIM carries one or two of the longest frames in a burst of its robust mode, so little changes
there. Twelve stations, 40 seeds, no correctness problem in any run:

| | Accepted before | Accepted now | Bursts before | Bursts now |
| --- | --: | --: | --: | --: |
| Without QSY | 73.6% | 75.0% | 23,360 | 21,578 |
| With QSY | 98.8% | 98.9% | 18,882 | 18,211 |

Five records over a channel that loses 15% of the bursts, 398 runs: 1,988 of 1,990 accepted, against
1,989 before, in 186 s on average against 189 s. With Pyrsos-DATAC the scenarios are run in T7.7.
