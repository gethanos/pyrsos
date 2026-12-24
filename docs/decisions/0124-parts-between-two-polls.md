<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0124 The parts between two polls

- Task: before T7.7
- Status: accepted
- Wire impact: none

## The defect

A sender asks for an acknowledgement on the last part of a record and at least once a burst (0044 points 6
and 7). It took the frames of a burst from the adapter. On a link profile whose burst carries one frame, every
part of a record was then answered by a burst of its own.

## Decision

A sender polls once a burst, but not before **four parts** where a burst carries fewer. It keeps as many new
parts queued. The end of a record polls as before, and so does the last part when nothing more follows. The
adapter still declares what a burst carries, and nothing else.

Pyrsos-SIM declares 8 and Pyrsos-DATAC 4: for them nothing changes.

## Measured

A record of 2,000 bytes between two stations alone on the channel, with the airtimes and the reception of
Pyrsos-DATAC in the model of T7.7, means of 16 seeds in seconds. Every record was accepted.

| Parts between two polls | 1 | 2 | 4 | 8 | 16 |
| --- | --: | --: | --: | --: | --: |
| 3 dB, steady, one way | 222 | 164 | 134 | 123 | 117 |
| 3 dB, steady, a record each way | 473 | 334 | 291 | 278 | 258 |
| 15 dB, steady, one way | 222 | 131 | 78 | 80 | 103 |
| 15 dB, steady, a record each way | 473 | 284 | 175 | 183 | 222 |
| 2 dB, fading, one way | 255 | 193 | 160 | 164 | 156 |
| 2 dB, fading, a record each way | 532 | 384 | 362 | 364 | 324 |

One is the worst everywhere, and four is within 15% of the best on the weak links and the best on the strong
ones, where the modem's choice of its mode needs the answers.
