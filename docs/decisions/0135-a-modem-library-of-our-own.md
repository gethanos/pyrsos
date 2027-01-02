<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0135 The modem library comes with Pyrsos

- Task: T7.13; the shorter bursts of T7.14 and T7.15 need it
- Status: accepted
- Wire impact: none. The two modes of Pyrsos-DATAC are sent as before

## Context

The modem used the codec2 library of the distribution. That has three limits. Version 1.2.0, which Debian 13 and
Ubuntu 24.04 have, cannot make a mode with settings of its own, which the shorter bursts are. The next major
version builds the data modes only when asked to. And six receivers, which these modes need, took 109 % of one
core of a Raspberry Pi 4 on noise (measured), so they cannot follow the sound in one thread.

## Decisions

1. **Pyrsos brings its own library,** made of the parts of codec2 1.3.0 (commit 78bad41) that its data modes need.
   The distribution's codec2 is no longer used. This replaces point 3 of 0111 on which library is accepted;
   that the waveform is pinned stays.
2. **The source is in the repository,** in `native/modem`: codec2's 13 C files and their headers as released, Pyrsos'
   changes as a patch, and two files of our own. The build needs no other project's repository, now or later. The
   nightly run compares the files with codec2's release.
3. **The built library is in the package,** for Linux on x86-64 and on 64-bit ARM, 0.4 MB each. `uv sync` installs it
   like any other file: no compiler, no administrator, no network afterwards. Wheels from a package index would
   need an account and a release for each change; they stay possible.
4. **Anyone can check it.** One version of one compiler makes both files, on any computer, byte for byte. CI builds
   them again for every pull request and refuses a difference.
5. **On another platform** `native/modem/build.sh` builds the library with the computer's own compiler, and
   `PYRSOS_CODEC2` names it. This is also how an operator uses a changed one, as codec2's licence, LGPL-2.1,
   provides. Windows and macOS have no library yet; the demo does not need it.
   *Changed in 0151: Windows on x86-64 has one. Changed in 0183: macOS has one for Apple chips.*
6. **Python asks for a mode by its name.** The settings are in `pyrsos_modem.c`, and no structure of codec2 leaves the
   library. It has ten functions, and nothing else in it is visible to the process.
7. **Six modes are in it:** DATAC4, DATAC3 and DATAC1 as codec2 defines them, and three shorter ones. The link profile
   uses DATAC3 and DATAC1, as before; the others are 0136's and 0137's.

   | Mode | Payload | Burst | Carriers of | Data frames | Code | Unique word, errors accepted | Threshold | Preamble seed |
   | --- | --: | --: | --- | --: | --- | --- | --: | --: |
   | N30 | 30 bytes | 2.97 s | DATAC4 | 25 | H_256_768_22 | as DATAC4 | 0.40 | 542 |
   | C54 | 54 bytes | 2.53 s | DATAC3 | 21 | as DATAC3 | as DATAC3 | as DATAC3 | 656 |
   | C30 | 30 bytes | 1.43 s | DATAC3 | 11 | H_256_768_22 | 24 bits, 6 | as DATAC3 | 376 |
8. **Each shorter mode has a preamble of its own.** codec2 makes the preamble of every mode from the same seed, so
   modes on the same carriers share it, and a receiver starts on the bursts of the others. The patch adds the
   seed as a setting. The three were chosen from 400 for the least likeness to the others.
9. **The start of a burst is searched by fast Fourier transform.** It is nearly all the work of an idle receiver.

## Results

**Against codec2 1.3.0 with its own search,** both given the same sound: 1,440 bursts, 240 for each mode, at the edge of
reception, steady and fading, on frequency and 37 Hz beside it. Every payload, every failed checksum, every time
and every estimate of the signal-to-noise ratio was the same. The samples sent differ by at most 1 of 32,767,
since the library rounds its sines itself. It does so alike everywhere: the ARM file, run in an emulator, gave the
samples and the results of the x86-64 file.

**Preambles.** Of 40 bursts each at 0 and 10 dB, steady and fading, on receivers of the other modes on the same
carriers: with a common preamble up to all 40 were reported as failed bursts, and a receiver stayed inside a
burst for up to 2.6 s after its end. With their own, only DATAC4's bursts still set off a receiver, that of N30, 11
times in 160, and it was held for 0.2 s at most, on average.

**Processor time** of six receivers on noise, one core of a 2.1 GHz x86-64 server: 23 % with codec2's search, 5 % with
this one.

## Limits

- The library as shipped has not run on a Raspberry Pi. What it saves there is not measured.
- 32-bit ARM is not among the shipped files, and its build is not tested.
- All results are from simulation. None is from a radio.
