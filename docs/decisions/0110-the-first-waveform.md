<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0110 The first link profile uses the DATAC waveforms, through the codec2 library

- Task: T7.1
- Status: accepted
- Wire impact: none; the link profile is written in T7.3

## Context

The first link profile needs an open waveform and software that produces it. Pyrsos brings its
own sessions, acknowledgements, retransmission and pacing, so what it needs from a modem is
single frames, sent and received exactly, a robust mode that is heard whatever faster mode is in
use (spec 11.2, 11.5), a prompt view of the channel (spec 3.5 item 6) and PTT left to the
transmit controller (spec 3.5 item 8).

Four candidates were examined on 2026-12-22 and 2026-12-23, at these versions:

| Candidate | Version | Licence | Waveforms |
| --- | --- | --- | --- |
| codec2 library, raw data interface | e39d3f9 | LGPL-2.1 | DATAC modes |
| Mercury | 907ea5b | GPL-3.0 | DATAC modes and its own |
| ARDOP (ardopcf) | e27af04 | MIT | ARDOP FSK, PSK and QAM |
| FreeDATA | 2b3f037 | GPL-3.0 | DATAC modes and its own, through the codec2 library |

codec2, Mercury and ARDOP were built and run on Linux; FreeDATA was read only. Mercury and ARDOP
ran as pairs of programs exchanging audio through virtual sound devices in real time. Nothing
here was measured on a radio.

## Findings

**Single frames without the modem's own connection.**

- codec2: yes. Payload sizes are fixed: DATAC4 54 bytes, DATAC3 126, DATAC1 510. Every one of
  60 frames in the three modes, mixed, was received exactly, in noise at 10 dB (measured).
- Mercury: sending, yes; a frame given to its broadcast port goes out unchanged. Receiving, only
  when the first byte carries one of its own packet types; a frame that starts as a Pyrsos frame
  does was sent, and was not delivered (measured). It reports PTT, not the end of each frame, and
  a queued frame cannot be withdrawn (read).
- ARDOP: yes, in its FEC mode; 24 of 24 frames were delivered once and exactly. Two frames queued
  together were cut at other places, so an adapter gives it one at a time (measured).
- FreeDATA: its interface offers transfers and messages of its own; the frame type its single
  frame command uses is not defined in this version (read).

**A robust and a faster mode heard together.**

- codec2: one receiver is opened per mode. Three receivers on the same audio confused no frame,
  and one hour of noise gave no false frame in any mode (measured). Occupied bandwidth follows the
  mode: 250, 500 and 1700 Hz.
- Mercury: when idle it hears one selected data mode, and its own control mode (read; frames in
  two other modes were not delivered, measured).
- ARDOP: the receiver follows the frame's own mode and bandwidth (measured).
- FreeDATA: selects the modes it decodes from its session's state (read).

**Sensing a busy channel.**

- codec2: the library has no detector for other signals. It reports its own mode's signal 0.4 s
  after a burst starts. A simple energy detector, tried on the same audio, needed 0.15 to 0.2 s at
  0 dB and above, and gave no false alarm in ten minutes of noise (measured).
- Mercury: a detector that is off by default; 0.5 s after PTT, reported for 6 of 20 bursts about 8 s
  apart, for a reason not examined (measured).
- ARDOP: 0.3 to 0.45 s after PTT, reported for 19 of 24 bursts (measured).
- FreeDATA: judges parts of the passband from the audio spectrum (read).

**Audio offset for each transmission.**

- codec2: the caller owns the samples and can shift them. The receiver accepts an error of 50 Hz
  and none of 60 Hz. Two DATAC4 signals 500 Hz apart were both usable in one passband, the wanted
  one decoded 20 times of 20 with the other 30 dB stronger; at 300 Hz apart, up to 10 dB stronger
  (measured, without a radio's AGC and filters, and without fading).
- Mercury, ARDOP, FreeDATA: no command for it was found (read).

**Performance on a poor channel.** Two paths 2 ms apart with a Doppler spread of 0.7 Hz, the same
channel for both waveforms, 100 frames for each figure, signal-to-noise ratio in 3 kHz. Frames
received of 100 (measured):

| Mode | Bandwidth | Payload | Burst | -4 dB | 0 dB | 5 dB | 10 dB | 15 dB |
| --- | --: | --: | --: | --: | --: | --: | --: | --: |
| DATAC4 | 250 Hz | 54 bytes | 5.4 s | 86 | 98 | 100 | 100 | 100 |
| DATAC3 | 500 Hz | 126 bytes | 3.4 s | 1 | 71 | 99 | 100 | 100 |
| DATAC1 | 1700 Hz | 510 bytes | 4.4 s | 0 | 3 | 80 | 100 | 100 |
| 4FSK.200.50S | 200 Hz | 16 bytes | 2.3 s | 1 | 23 | 70 | 84 | 92 |
| 4PSK.200.100 | 200 Hz | 64 bytes | 4.4 s | 0 | 20 | 69 | 93 | 96 |
| 4PSK.500.100 | 500 Hz | 128 bytes | 4.4 s | 0 | 0 | 6 | 53 | 82 |
| 4PSK.2000.100 | 2000 Hz | 512 bytes | 4.4 s | 0 | 0 | 0 | 0 | 8 |

With noise only and no fading, 4PSK.500.100 passed 30 of 30 from 3 dB and 4PSK.2000.100 at 10 dB,
so the difference is the fading. ARDOP can repeat frames and combine the copies; that was not used.

The codec2 project publishes 90% for DATAC4 at -4 dB, 74% for DATAC3 at 0 dB and 92% for DATAC1 at
5 dB on such a channel. Its own channel program gave 85%, 78% and 85% over 300 frames each, when
the signal-to-noise ratio was taken within the burst and not over the silences between bursts.
T7.2 settles whether that is close enough to trust the bench.

**Two programs, one waveform.** Mercury and the codec2 library decoded each other's DATAC3 frames
through the virtual sound devices: 20 of 20 from codec2 to Mercury, and 18 of 20 from Mercury to a
recording decoded with codec2. A Mercury receiver missed as many of Mercury's own (measured).

**Cost of listening.** Three receivers took about 8% of one core of the test computer (measured).
A Raspberry Pi was not measured.

## Decisions

1. **The waveforms are DATAC4, DATAC3 and DATAC1.** They are open, carry single frames, get
   narrower as they get more robust, and hold up best on the poor channel tested. Which of them the
   profile takes, and how it fits frames to their payloads, is T7.3's.
2. **The first adapter uses the codec2 library directly.** It gives exact frames, a receiver for
   each mode, the samples, and no PTT of its own. Sound input and output, the busy detector, and
   the choice of when to transmit are then the gateway's work (T7.4, T7.8).
3. **Mercury is the candidate for the second adapter** (K05, T7.6), since it already produces the
   same waveform with separate software. It needs a way to deliver frames that do not carry its
   packet types, and to hear two modes at once. The profile is not shaped around either; a
   change is offered to that project, or another second adapter is chosen, in T7.6.
   *Corrected in 0117: K05 is met by Pyrsos-SIM and Pyrsos-DATAC; a second open modem is a goal of
   its own.*
4. **The waveform is pinned.** The profile names the exact version of the codec2 library its
   waveforms are taken from, so that a later change there cannot change what is sent unnoticed.
   The library builds its data modes only when asked to, so the gateway checks for them at start.
   *Corrected in 0111: the waveform itself is pinned, by a test; it is the same from codec2 1.2.0
   on, whose usual packages include the data modes. Since 0135 the library comes with Pyrsos.*
5. **Audio offsets are left out of the first profile.** The result above shows that they can work
   in software. Whether they do through a radio is measured first (T7.10).

## What this does not show

Nothing here says how the waveforms behave through a radio, its filters and its AGC, on a small
computer, or on a real path. The busy detector was a trial, tested against one kind of noise.
