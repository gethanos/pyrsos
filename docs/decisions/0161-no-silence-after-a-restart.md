<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0161 No silence after a restart

- Task: T7.24
- Status: accepted
- Wire impact: none; specification 4.4 changes

## Context

A station sent no beacon, call or answer to a call for the first 120 s after its start (specification 4.4). Its discovery frames are numbered
from a random start, and a station that heard it shortly before could take the new numbers for old ones.

For the operator this looked like a fault. In four starts on Windows on 2026-12-29 the first call went out 121 or 122 s after the start, and
the page said that it waited for a free channel. In a fifth, a call made some seconds after the start was given up after 118 s without
having been sent once.

## Decisions

1. **A gateway goes on with the numbers of its last run,** which its store keeps, and may send at once. Whoever heard it before takes its next
   frame for a newer one.
2. **The store is told ahead, 64 numbers at a time.** What it holds is beyond every number used, however the program ended, and it is written
   once for 64 frames.
   *Added since: a store that fails later in a run keeps no frame back, so more numbers may be used than it was told of. A restart
   therefore begins 256 numbers beyond what the store holds. A hundred starts within two minutes, none of them heard, still count as
   newer.*
3. **A new store starts anywhere, without a silence.** It is taken for a station that has not run before.
4. **A station whose store fails at the start is silent for 120 s, as before,** and so is one without a store, as in the simulations.
5. **The first beacon still waits.** By then the station has listened for two minutes and knows better how many others there are (0129).

## Evidence

- Sixty restarts in a row, each at another point of a block and over the end of the number space: a receiver takes every frame for new.
- A whole gateway in real time calls within seconds of its start.

## Limits

- A station that moves to another computer or to a new store within two minutes of its last transmission may not be heard by those who
  heard it then, until their two minutes are over.
- The first start with this version finds no number in an older store, and counts as in point 3.
- *Added since: a run that sends more than 256 discovery frames after its store has failed, and is then started again within two minutes with
  the store working, may not be heard until those two minutes are over.*
