<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0140 After the second session with the modem on a radio

- Task: T7.15
- Status: accepted
- Wire impact: none

## Context

On 2026-12-26 the short bursts (0136) and the narrow modes (0137) went out through a real radio for the first time, a Xiegu G90 on
a Raspberry Pi 4. The results are in `docs/radios/xiegu-g90.md`. Bursts of one block did what they should. The longest
transmission, three bursts for a long frame on a narrow channel, was cut by the watchdog both times, 16.5 s after the key.

The modem made the sound of the whole transmission, and converted it to the card's rate, after the radio was keyed. That took
longer the longer the burst was, and on the Raspberry Pi more than the 300 ms which the watchdog allows over the airtime.

## Decisions

1. **What takes time is done before the radio is keyed.** The port has the modem make the burst's sound (`prepare`) once the
   controller has granted the transmission. If the radio is then not keyed after all, the rate items in the burst are
   spent, as in a burst that was lost on the way.
2. **The sound is converted to the card's rate while it plays,** 50 ms at a time, in the thread that feeds the card. A long burst
   so starts as soon as a short one.
3. **The allowance stays 300 ms.** It covers what does not depend on the length: the key command, the sound kept ahead of the card
   and the certainty that the burst is over.
