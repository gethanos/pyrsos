<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0113 The modem adapter, and what the bench says about it

- Task: T7.4
- Status: accepted
- Wire impact: none

## Decisions

1. **The adapter plays and hears through an `AudioDevice`,** which gives it sound with a time and plays
   what it is given. The bench's device is `sim/audiobench.py`; the sound card's is T7.8. The
   adapter reads no device, keeps no thread and never keys the radio: a job is submitted under a
   grant of the transmit controller and is played at once. It reports no PTT event, since it
   does not see one (spec 3.5 item 3).
2. **It listens in both modes at once,** and is deaf while it transmits. A cancelled job falls silent
   at once, and says whether any of its burst had been played.
3. **The channel is busy** while there is energy on it or a receiver is inside a burst. Energy is
   compared with the noise floor in the band of each mode: 3 dB above it is busy, and clear needs
   half a second below 2 dB. The floor is the quietest 2% of the last two minutes. The station's own
   transmission counts as busy, so that the channel is clear again only after listening to it.
4. **Timing.** Transmission ends with the waveform; reception is the moment a block is complete. The
   declared uncertainty is the device's own for transmission, and 200 ms more for reception.
5. **The ratio reported is the modem's estimate,** converted to 2500 Hz and marked as estimated.
6. **The station takes its frame sizes from the adapter.** The session MTU, the discovery maximum and
   the frames of a burst come from the adapter's capabilities. The first two were fixed in the
   station before, so a modem with a smaller MTU would have refused its longer frames.

## Measured on the bench

Without a radio, a sound card or an AGC; fading is two paths 2 ms apart with a spread of 0.7 Hz.

**Busy detection.** One hour of noise gave no false alarm from the energy detector, and neither receiver
found a burst in it. From the start of a burst to the busy report of the adapter, 384 bursts from 0 to
20 dB, steady and fading: half within 56 ms, the slowest 179 ms. The energy detector alone, 15
bursts for each figure, missed none down to -3 dB, where the slowest took 2 s in fading. The channel is
reported clear about 0.65 s after a burst ends.

**Reception.** A block was reported 50 to 57 ms after its burst ended, and once 101 ms, in 381 bursts.

**The modem's estimate of the signal-to-noise ratio** reads low, and levels off. Six bursts for each
figure, without fading, in 3 kHz:

| True | 0 dB | 3 dB | 6 dB | 10 dB | 15 dB | 20 dB | 30 dB |
| --- | --: | --: | --: | --: | --: | --: | --: |
| DATAC3 | -1.0 | 1.3 | 3.6 | 6.0 | 7.8 | 8.5 | 9.0 |
| DATAC1 | none decoded | 2.5 | 4.4 | 7.4 | 10.5 | 12.1 | 13.0 |

The profile's provisional rate criteria and quality classes are stated in terms of this estimate.

**A receiver keeps to the burst it has found** until the end that burst should have, whatever happens
meanwhile. A burst cut short therefore hides the next one for the rest of its time. The same is true
of collisions. Of 12 stronger DATAC3 bursts, 6, 10 or 20 dB above a weaker one of 5 dB:

| The stronger starts | 1 s before | 0.3 s before | 0.2 s after | 0.6 to 3 s after |
| --- | --: | --: | --: | --: |
| Received | all | all | none | none |

The simulator lets the stronger of two bursts win from 6 dB up, whichever starts first (decision 0097),
so it is optimistic about bursts that start second. T7.7 puts this right with the rest of the
recalibration. A second receiver, started when the first finds a burst, received 6 to 10 of the 12 that
started 0.6 to 3 s after, and 1 or 2 of those that started 0.2 s after. Whether to add it is decided
separately. *Corrected in 0114: it is added, and better figures are given there.*

## Limits

- A signal that never pauses for two minutes, or that was there when the station began to listen, is
  taken for the noise floor and not sensed.
- A radio's AGC and filters change the level of the noise with the signal. The thresholds and the two
  minutes are checked on a radio in T7.10.
- The quality class is left out of the adapter's reports until T7.5, which sets the rate criteria.
  *Corrected in 0116: until T7.7.* *Changed in 0123: it is not reported.*
