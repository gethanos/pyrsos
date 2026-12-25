<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0138 A band filter and a limiter before the receivers

- Task: T7.16
- Status: accepted
- Wire impact: none. Nothing that is sent changes

## Context

The modem's receiver finds a burst by comparing its preamble with all the power it is given. A strong signal beside
the mode's carriers, inside the radio's passband, therefore hides a burst that is clear to hear. So does the static
of a thunderstorm, whose crashes are far stronger than the noise between them. Both are common on HF, and the
bench had neither.

## Decisions

1. **Each receiver gets the sound of its own band only.** A filter of 257 taps lets through 1290 to 1710 Hz for modes 2 and
   3, 1080 to 1920 Hz for modes 0, 4 and 5, and 600 to 2400 Hz for mode 1. That leaves room for the 50 Hz that two
   stations may differ.
2. **A limiter follows it.** It cuts every peak at 4 times the level, which is the lowest of the medians of the last
   six pieces of 50 ms.
3. **The filter comes first.** A limiter before it cuts a strong neighbour too, and the pieces fall into the band.
4. **The limiter cuts peaks, it does not silence them.** A strong burst after a quiet moment looks like a crash at first. Cut to an
   even height its beginning is still found; silenced, the burst is lost.
5. **Four times, and 300 ms.** With three times the level, DATAC1 lost bursts in plain noise. With 600 ms the
   beginning of a burst is cut for longer, and then a second burst over it does more harm: of the same overlapping pairs
   697 bursts arrived, against 775 with 300 ms and 789 without a limiter or filter. With 200 ms the limit rises while the preamble of N30 sounds,
   and strong bursts were lost.
6. **The busy detector hears the sound as it comes,** as before. A neighbour in the passband still counts for whether the
   channel is free.
7. **The station's own transmission has no level.** The receivers get silence while the station sends, and the limiter leaves it out,
   so that an answer is not cut for being louder than nothing.
8. **The time a block is reported with allows for the filter's delay** of 16 ms.
9. **The rate control stays as it is.** The modem's estimate falls by about 0.1 dB near the 2.5 dB at which a receiver asks for
   the fast mode, and lower thresholds did not do better.
10. **The figures of the model (0123) are measured with both steps.** So are the delays with which a station
    notices a busy channel: a weak burst is noticed by the receivers, not by the busy detector. The model reports a block 70 ms after its burst, in place of 55.

## Results

200 bursts for each figure, over two simulated paths 2 ms apart with a spread of 0.7 Hz, received without and with both steps. The
noise is a recording of 14.113 MHz with a Xiegu G90, and the ratio is against it, in 3 kHz. The bursts were added to
the recording by computer.

| Beside the burst | DATAC3, 3 dB | C54, 2 dB | C30, 3 dB | DATAC4, -2 dB | N30, -2 dB | DATAC1, 8 dB |
| --- | --: | --: | --: | --: | --: | --: |
| Nothing | 194, 198 | 190, 195 | 184, 190 | 177, 174 | 184, 181 | 190, 191 |
| A keyed carrier, 10 dB stronger | 153, 194 | 125, 194 | 146, 186 | 182, 185 | 179, 177 | 191, 195 |
| The same, 20 dB stronger | 36, 188 | 39, 192 | 41, 186 | 168, 173 | 173, 175 | 36, 195 |
| The same, 30 dB stronger | 5, 187 | 6, 191 | 8, 181 | 57, 157 | 76, 168 | 0, 185 |
| Real signals beside the band | 100, 194 | 78, 198 | 89, 188 | 172, 179 | 179, 180 | 188, 192 |
| The same, 10 dB stronger | 0, 187 | 0, 190 | 2, 179 | 154, 177 | 157, 182 | 105, 195 |
| Real static, one crack a second | 165, 189 | 169, 188 | 168, 181 | 167, 181 | 172, 180 | 82, 141 |
| The same, 10 dB stronger | 48, 148 | 90, 169 | 95, 159 | 57, 155 | 60, 148 | 8, 63 |
| Real static, four a second | 81, 153 | 111, 172 | 101, 149 | 109, 145 | 103, 151 | 6, 42 |
| The same, 10 dB stronger | 0, 15 | 5, 66 | 10, 61 | 0, 43 | 3, 49 | 0, 0 |

- **A carrier** is keyed, 500 Hz from the middle for modes 0, 4 and 5, 350 Hz for modes 2 and 3, 1100 Hz for mode 1.
- **Real signals** are those of a recording of 14.080 MHz without what lies in the mode's own band. Signals in the band itself are not
  helped by either step.
- **Static** is nine real cracks of 5 to 70 ms from a recording of 7.104 MHz, their peaks 24 to 31 dB above the noise, repeated at
  random times.

**A steady tone inside the band,** in the recording of 7.104 MHz: 772 of 1,800 bursts of the six modes with both steps, 769 without.

**Strong bursts,** 15 to 40 dB over the noise, fading: of 300 C30 bursts 4 were lost at 40 dB and at most one below,
of 100 DATAC1 bursts none at 15 dB and 3 at 32 dB, and of 100 DATAC4 bursts 1 at 15 dB and 1 at 22 dB. C54, DATAC3 and N30 lost none.
Without the two steps none was lost.

**Bursts that overlap:** of the 34,560 pairs of the model's figures 25,735 bursts arrive with both steps and 26,302 without, 2% fewer. The earlier
burst has to be a little stronger than before to survive a second one.

**Twelve stations,** the scenario of 0105, by the model, on the same 300 seeds, records accepted:

| | Without the two steps | With them |
| --- | --: | --: |
| Steady paths, without QSY | 92.0% | 91.6% |
| Steady paths, with QSY | 99.95% | 99.89% |
| Fading paths, without QSY | 85.1% | 84.6% |
| Fading paths, with QSY | 99.6% | 99.4% |

The standard error is 0.5 to 0.8 points without QSY and up to 0.2 with it, so the difference is not larger than chance, though it is a
small loss in all four, as the overlaps would give. No run broke a correctness check. Asking for the fast mode at 2.0 or 1.5 dB
in place of 2.5 changed the figures by 0.1 points at most.

## Limits

- The recordings are from one radio and one place, two minutes each, with little static. The fading, the bursts and the
  crashes' times are simulated. Neither step was tried with bursts received by a radio.
- The model has neither neighbours nor static, so it shows only what the two steps cost, not what they give.
- With the same cracks 10 dB stronger and four a second, most bursts are still lost.
- The processor time on a Raspberry Pi is not measured. A station has three filters with their limiters, one for each width. On an
  x86-64 server they take 0.4% of one core together, a tenth of what the six receivers take.
