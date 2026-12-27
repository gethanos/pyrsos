<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0112 The first link profile: DATAC3 for control, DATAC1 for speed

- Task: T7.3
- Status: accepted
- Wire impact: a new link profile below Pyrsos; no Pyrsos frame changed

## Context

Decision 0110 took the DATAC4, DATAC3 and DATAC1 waveforms and left the profile to T7.3. The choice
that is hard to change later is the robust mode: beacons, calls, acknowledgements and recovery
all use it, and every station has to hear it.

Every control frame of the twelve-station scenario is 14 to 40 bytes long, so each fits one block of
DATAC4 or DATAC3. A waveform sends whole blocks: a beacon of 27 bytes takes 3.4 s in DATAC3 and
5.4 s in DATAC4, where Pyrsos-SIM's robust mode takes 1.4 s.

| Control in | Occupied | Beacon | At 0 dB | At -4 dB |
| --- | --: | --: | --: | --: |
| DATAC3 | 720 Hz | 3.4 s | 73% | 4% |
| DATAC4 | 300 Hz | 5.4 s | 96% | 82% |

The last two columns are bursts received on the bench of decision 0111, over two paths 2 ms apart
with a spread of 0.7 Hz, 1,000 bursts for each figure.

The twelve-station scenario was run with these burst lengths, an MTU of 124 and data in DATAC3 in
both cases, on 40 seeds. Records accepted:

| Control in | Without QSY | With QSY |
| --- | --: | --: |
| DATAC3 | 45.8% | 78.0% |
| DATAC4 | 31.5% | 47.7% |

This is a rough comparison. No session left the robust mode, the timers were those of Pyrsos-SIM, and
every path had 5 dB or more, so DATAC4's reach counted for nothing.

## Decisions

1. **The profile is `docs/profiles/pyrsos-datac.md`,** ID `0x8002`, version 1, in the experimental
   range. It gets an interoperable ID when T7.11 registers it. *Changed in 0142: it is `0x0001`.*
2. **DATAC3 is the robust mode.** On a shared calling frequency the time control traffic takes
   decides how many stations fit. The cost is reach: on a poor channel little arrives below 0 dB,
   where DATAC4 works about 4 dB lower. *Changed in 0136: two shorter bursts on its carriers stand for it where
   they hold what is sent.*
3. **DATAC1 is the faster mode,** for record and datagram frames, on channels that permit its
   bandwidth. Sessions start in DATAC3 and move up when the receiver asks. On the same bench 38%
   of its bursts arrive at 3 dB, 82% at 5 dB and 99% at 8 dB, which gives the first rate criteria. *Corrected in 0113: these are true
   ratios, and the modem's estimate reads lower, so the profile states the criteria in its terms.*
4. **DATAC4 is left out of this profile, not out of Pyrsos.** A profile's robust mode has to be its
   most robust one (spec 11.2), so with DATAC4 in the ladder every control frame would use it. It
   can carry a weak-signal profile of its own.
   *Changed in 0137: it is in this profile, for channels that permit only a narrow signal.*
5. **MTU and discovery maximum are 124 bytes:** a DATAC3 block less one byte for the format and one
   for the length. No frame is cut below Pyrsos, and a DATAC1 block carries four full frames.
6. **Items, not one frame per block.** Frames share a block, and link control travels with them, so
   that an acknowledgement or a rate change need not cost a burst of its own. Unknown link
   control items are skipped, which leaves room for later ones.
7. **Rate items name their session.** Pyrsos-SIM's do not, which serves one link only (decision 0045).
   *Corrected in 0116: RATE_ACCEPT is removed, and the criteria are those of 0116.*
8. **One block per burst, and no link ARQ.** Records are already retransmitted by the transport.
   Whether several blocks per burst are worth their longer collisions is measured in T7.5.
9. **The stated bandwidth is the measured one.** DATAC3 and DATAC1 hold 99% of their power in 720 and
   1690 Hz; the nominal 500 and 1700 Hz describe the carriers only. *Decision 0110's table gives the
   nominal figures.*

## What this means for earlier results

The many-station results of M6 used Pyrsos-SIM's airtimes, which are shorter than this profile's
for control frames. They stand for the simulated profile and are not a forecast for this one. T7.7
repeats them with this profile's figures.

## Limits

Reach, timing and rate criteria come from the audio bench. The values marked provisional in the
profile are not tuned. Nothing here was measured on a radio.
