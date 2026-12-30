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

The check of the transmit level (0132, 0134) ended too high. Each burst is 3 dB louder than the last, so the power should double.
With the radio set to 20 W it went 4, 7, 11, 15, 17, 20 and 20 W: the radio limits from the third burst on, but its power still
rose up to the sixth, and the check kept the level of the fifth. On a narrow channel each burst of the check took 16 s. And during
a call the page said only "Calling", for up to three minutes, so the operator could not tell a pause from a fault.

## Decisions

1. **What takes time is done before the radio is keyed.** The port has the modem make the burst's sound (`prepare`) once the
   controller has granted the transmission. If the radio is then not keyed after all, the rate items in the burst are
   spent, as in a burst that was lost on the way.
2. **The sound is converted to the card's rate while it plays,** 50 ms at a time, in the thread that feeds the card. A long burst
   so starts as soon as a short one.
3. **The allowance stays 300 ms.** It covers what does not depend on the length: the key command, the sound kept ahead of the card
   and the certainty that the burst is over.
4. **The check of the transmit level asks for the power in watts** in place of whether it rose. It keeps the last level at which the
   power rose as much as the level did, to within 1.5 dB, which is more than a reading to the whole watt is wrong at a few watts. With
   the readings above, and with those of 2026-12-25 at 10 W, it ends at the same level, 33 dB below the card's loudest. The page
   and the terminal ask alike, and the API takes `answer` as a number, 0 for no power.
   *Changed in 0169: one reading that is behind no longer ends the check; the next, louder burst confirms it.*
5. **A burst of the check is one block of the robust mode in use,** so 5.4 s on a narrow channel.
6. **During a call the page shows which try it is, of how many, and what comes next:** that the station transmits, waits for a
   free channel, or listens, with the seconds until the next try or until the call is given up. `GET /api/v1/sessions` has
   it as `call`. The seconds are the earliest time: a channel that is not free then makes the call wait.

## Limits

- The corrections were not tried on the radio. The slow computer was reproduced in a test, with the sound made about as slowly as on
  the Raspberry Pi, where the old code fails and the new one does not.
- The bursts of 30 bytes, C30 and N30, were not sent: a station alone has nothing that short to say. They use the carriers
  of the others.
- No other radio has received any of it.
- A level set by the old check stays until the check is made again. On a radio that limits early it is too loud.
