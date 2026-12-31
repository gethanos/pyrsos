<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0137 Pyrsos-DATAC on a narrow channel

- Task: T7.15
- Status: accepted
- Wire impact: two more modes in Pyrsos-DATAC, and frames in parts in one of them. No Pyrsos frame changed

## Context

DATAC3, in which stations call, occupies some 720 Hz. On 30 m, and wherever else the use of a band leaves room for
narrow signals only, that is too much. A second link profile would split the stations: they hear each
other only on a profile they share, and a session cannot change its profile. A station hears what it listens for, so
the narrow modes have to be there before the first version that is released for use on the air, as the short bursts (0136).

DATAC4 occupies 300 Hz and receives bursts at a ratio some 4 dB lower than DATAC3. Its block holds a frame of 52 bytes. The
smallest MTU the specification allows is 64, and a session keeps its MTU for life, wherever it moves.

## Decisions

1. **DATAC4 and N30 join the profile** as modes 2 and 3: 54 bytes in 5.39 s and 30 bytes in 2.97 s, on the same four
   carriers (settings in 0135 point 7).
2. **The channel decides.** Where mode 0 is permitted everything is as before. Where it is not, by the channel profile or the
   operator's choice, modes 2 and 3 take the place of all the others: mode 2 is the robust mode there, mode 3 stands for it
   where it holds what is sent. Both are more reliable than mode 0, so spec 11.2 permits them in its place, and the specification
   is not changed. There is no faster mode on a narrow channel, so no rate control either.
3. **Every station listens for all six modes, always.** A station that keeps to a narrow signal and one that does not
   hear each other, and each sends in the modes of its own channel.
4. **The MTU stays 124 bytes.** On a narrow channel a longer frame than a block goes in two or three parts, each in a burst of
   its own, one after another in one transmission (internal segmentation, spec 11.1). The part's code takes one byte, and
   the last part's length another. That parts belong together is known by their times, and checked by the frame's CRC. A third
   part makes a transmission of 16.2 s.
5. **New records are cut into fragments of 103 bytes there,** which is what two parts hold. The adapter declares it
   (`fragment_max`), and the transport cuts by it. Spec 7.2 says that fragments should fill the MTU, and leaves room for a reason:
   on a narrow channel a third part costs more time than it carries bytes, and any lost part loses the frame. A
   record that fits one frame of the MTU still goes as one, as 7.2 demands.
6. **The declaration follows the channel.** The airtime of a robust burst and the size of a fragment change with it, and the
   transport is told (`link_changed`). Sessions that are open keep what they began with, except that the floor
   after a POLL follows at once.
7. **On a narrow channel the busy detector judges only the band of the narrow modes,** 1300 to 1650 Hz. A strong signal beside it
   is not in the way. The receivers still report the wider bursts of Pyrsos.
8. **On 30 m Pyrsos-IM proposes the narrow signal** (0132 point 5, which kept to the robust mode there). The setting is called
   `narrow_only`, and the operator can work there with the normal signal by "Use the dial's frequency".
9. **The longest key-down has to be at least 17 s** with a modem (`limits.max_key_down_s`, 30 s unless set). A station file with
   less does not start, and says so.

## Results

**Fragment sizes.** A record of 800 bytes between two stations with sound, over two paths 2 ms apart with a spread of 0.7 Hz, 8 or 9
runs each, the mean time until it was accepted:

| Fragment | 5 dB | 0 dB | -3 dB |
| --- | --: | --: | --: |
| 52 bytes, one burst | 232 s | 246 s | 277 s |
| 103 bytes, two parts | 170 s | 226 s | 234 s |
| 124 bytes, three parts | 183 s | 243 s | 446 s, and one of 8 not accepted |

**Whole stations on a narrow channel:** two gateways over fading channels, with a link lost for six minutes and restarts, deliver each
message once (K05), and the station tests of the catalogue pass. A session that moves to a narrow channel in the
middle of a record goes on (K04).

**Six receivers:** in 30 minutes of noise the channel was called busy once, for 0.35 s. They take 5% of one core of
a 2.1 GHz x86-64 server.

## Limits

- All of this is simulation. Neither mode has been sent by a radio, and a transmission of 16 s has not been tried on one.
  *Changed in 0140: DATAC4 was sent by a radio on 2026-12-26. The transmission of 16 s was cut by the watchdog, which is corrected there.*
- Many stations on one narrow channel were not run: the model of 0123 has no figures of these modes.
- The processor time of six modes on a Raspberry Pi is not measured with this library.
  *Measured on 2026-12-26: 37 to 40 percent of one core of a Raspberry Pi 4.*
- In the gateway the narrow signal goes with the calling frequency. A session that QSY moves keeps the signal it has, whatever the
  other frequency permits, so the operator lists only channels where it is right.
  *Changed in 0170: on 30 m it is narrow.*
- After a DATAC4 burst N30's receiver now and then reports a failed burst (0135). It changes nothing but a count.
