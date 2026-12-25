<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0111 The audio channel bench

- Task: T7.2
- Status: accepted
- Wire impact: none

## Context

The simulator decides what becomes of a burst from a model of a modem. From M7 on, real modems
decode real sound, so they need a channel that carries sound: with noise, fading, a frequency
offset and other stations' bursts, repeatable, and faster than real time. The Guide trusts such
a bench only after it reproduces published figures for a known modem.

## Decisions

1. **The channel** is `sim/audio.py`. Each direction between two stations has a signal-to-noise
   ratio, a delay, a frequency offset and, where wanted, two fading paths after ITU-R F.1487:
   complex Gaussian gains with a Gaussian Doppler spectrum, whose spread is twice its standard
   deviation. Bursts that overlap at a receiver add up, and the modem makes of them what it can.
   Fading and noise depend on the seed and the time only, never on what is sent or how the
   audio is read, as in decision 0097.
2. **The signal-to-noise ratio** compares the mean power of the burst itself, averaged over the
   fading, with the noise in 3 kHz. The silence before and after the burst does not count.
3. **The waveform is pinned, not the library.** For the payloads compared, the three DATAC modes
   give the same samples, every one of them, from codec2 1.2.0, 1.3.0 and e39d3f9 (interface
   versions 15, 16 and 17), so any codec2 library from 1.2.0 on is accepted, as Linux
   distributions package it. A test compares the waveform with a stored one. This replaces the
   pin of decision 0110 point 4. *Corrected in 0112: the stored waveform holds every 97th sample;
   the comparison of every sample was made once, by hand. Replaced in 0135: Pyrsos brings its own
   library, and CI installs none (point 5).*
4. **NumPy, for sound only.** The bench uses NumPy, through the optional extra `modem`. The
   protocol core still needs the standard library only, and the binding to the codec2 library
   does too.
5. **In CI** the codec2 library is installed and its absence fails the tests, as for Hamlib
   (decision 0085). CI sends 30 bursts for each figure and the nightly run 1,000, compared with
   the bench's own measured values below. `python -m tests.datac_bench 1000` prints the figures.

## Is the bench to be trusted?

The model is tested against its own statements: the noise level, the signal-to-noise ratio, the
power and the Doppler spread of the fading, and the number of fades 10 dB deep, for which there
is a closed form.

The codec2 project publishes how many of 100 packets arrive on two paths 2 ms apart with a
spread of 0.7 Hz. The project's own channel program, `ch`, was run beside the bench on such a
channel. Bursts received, 1,000 for each figure, standard error 1.2 to 1.7 points:

| Mode | At | Published, of 100 | codec2's `ch` | This bench | This bench, 1 dB more |
| --- | --: | --: | --: | --: | --: |
| DATAC4 | -4 dB | 90 | 83.6% | 82.5% | 88.6% |
| DATAC3 | 0 dB | 74 | 75.7% | 73.1% | not measured |
| DATAC1 | 5 dB | 92 | 84.2% | 82.5% | 92.6% |

The bench agrees with the project's own program in all three modes, within what 1,000 bursts can
tell. Both agree with the published figure for DATAC3 and are below those for DATAC4 and DATAC1
by about 1 dB. Counting the silence between bursts into the signal-to-noise ratio makes a
difference of that size, but it would then apply to DATAC3 too, and the published figures come
from 100 packets each; which of these it is was not established. The bench is therefore used
as it stands, and its figures are read as up to 1 dB pessimistic against the published ones.

Without fading, half of the bursts arrive at about -9 dB for DATAC4, -4 dB for DATAC3 and 1 dB
for DATAC1.

## Also seen on the bench

- A receiver accepts a frequency offset of 50 Hz, and none of 60 Hz, in every mode.
- When two DATAC3 bursts overlap, the stronger one arrived 10 times of 10 from 6 dB above the
  other, 8 times at 3 dB, and the first of two equal ones 3 times. The weaker one never did. The
  simulator's capture margin is 6 dB (decision 0097). *Corrected in 0113: this holds when the
  stronger burst starts first; one that starts after the receiver has found the weaker is lost.*

## Limits

There is no radio in the bench: no filter, no AGC, no distortion, and noise without crackle. The
fading model is the usual one for short tests and leaves out the slow changes of a real path.
