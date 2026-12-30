<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0169 The check of the transmit level makes sure

- Task: T7.15
- Status: accepted
- Wire impact: none

## Context

The check sends bursts, each 3 dB louder than the last, and the operator types the power the radio shows. It ended with
the first power that was 1.5 dB behind (0140). A Yaesu FT-991 showed 0.2, 0.4 and 0.8 W for the first bursts, and the check ended
at 85 percent with about 1.5 W. At 92 percent, set by hand, the same radio gave 10 W, so it was not at its limit.

A meter shows tenths of a watt poorly. With 0.8 W and then 1.1 W in place of 1.6 W, a wrong reading looks like a radio at its
limit. The check starts 36 dB below the card's loudest, so a radio that takes little of the computer's sound shows several such
powers.

## Decisions

1. **A power that is behind is confirmed by one more burst,** 3 dB louder. If its power is behind by another 1 dB or more, the
   radio is at its limit, and the level is the last one before the first of the two. If not, a reading was wrong, and the
   check goes on from the new one.
2. **At the card's loudest there is no louder burst,** so the first power that is behind ends the check there.
3. **A check that ends at the card's loudest says what is left:** the radio did not come to its limit, so if it gives less
   power than it is set to, the level of its data input is raised, in the radio's own menu. This holds for every radio.
   The setup lists do not name the level of each radio.
4. **The FT-891 has no USB sound card.** Its setup list asked for a USB audio input that it does not have. It asks for an external
   interface now, and for the rear jack as the input of the data mode.

## Checked

- The readings of the Xiegu G90 in 0140 end at the same level as before, with one burst more.
- In a simulation with readings up to 20 percent wrong, and a first power of 0.05 to 0.4 W, the old check ended more than 6 dB
  below the radio's limit in 24 to 48 percent of the runs, and the new one in fewer than 1 in 1,000.

## Limits

- The burst that confirms is louder than the radio's limit by up to 3 dB more than before, so one block goes out distorted.
- The readings of the FT-991 after 0.8 W were not written down one by one, so what the check was told at its end is not known.
- The new check has not been tried on a radio. The list of the FT-891 comes from what is published about it.
