<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0183 The modem library and the sound on macOS

- Task: T7.39, the second part of a station on macOS
- Status: accepted; not checked with a radio or with a real sound card
- Wire impact: none

## Context

A station on macOS could control its radio (decision 0182) and had no modem and no sound. The modem's sound goes through the station's
own sound card, opened by the gateway itself (0119), and its levels are the card's volumes (0132). macOS has CoreAudio for both.

## Decisions

1. **The package has the modem library for Macs with Apple chips,** `pyrsos-modem-darwin-arm64.dylib`, built from the same source with
   the same compiler as the others (0135, 0151), for macOS 11 and later. The compiler signs it, as these Macs demand, and it comes out the
   same byte for byte.
2. **CoreAudio's own thread runs a small part in C,** `native/sound/cycle.c`. That thread has a few milliseconds for each piece of sound,
   which Python cannot promise to keep to. The C part copies the samples between CoreAudio and a ring of sound in memory and never
   waits. The gateway fills and empties the ring; every other call to CoreAudio is made from Python. The library is in the package and is
   rebuilt and compared in CI like the modem's.
3. **What plays is taken for the gateway alone,** which CoreAudio calls hog mode. A notification of macOS or another program's sound does not
   go on the air through it. If another program has the card that way, the gateway refuses it and names the program. It refuses a card
   that macOS cannot keep for one program. The card is given back when the last stream that plays through it closes. What captures is not
   taken: another program may listen too.
4. **The device of 0119 stays as it is.** CoreAudio is a third stream under it. The card is set to 48 kHz or, where it has not that,
   44.1 kHz. The modem's one channel goes to the first two of the card, and the card's first channel is what it hears.
5. **Where a burst is comes from the times that macOS gives** with each piece of sound, with the delay that the card's driver states.
6. **Playback keeps 80 ms ahead and captured sound can wait 200 ms,** as on Windows (0154). Playback that runs dry and captured sound that
   finds no room are noticed in the C part. So is sound that CoreAudio leaves out when the computer was held up: it goes on some pieces
   later, which its own count of frames shows. A burst with such a hole is broken and fails, as one that ran dry. After a transmission is
   stopped, what CoreAudio took already is still played: one or two pieces of about 10 ms.
7. **A card that is gone, or whose rate another program changed, is given up** and opened again, as on the other systems.
8. **Levels are the card's own volumes,** in percent of their range in dB. Whenever a level is set the card is unmuted, and its input is not
   played to its output. For a card without volumes the modem's sound is made quieter, as elsewhere.
9. **A card is known by its place in the USB tree,** as on Linux. CoreAudio's name for it holds the USB device's serial number or its place.
   It is never matched by the product's name, which two cards of one model share. One that cannot be matched to a USB device is listed by
   CoreAudio's name, `coreaudio:UID`, and paired with no radio. The operator may write any device of CoreAudio in the station file that way,
   as `alsa:NAME` on Linux.
10. **macOS asks the operator whether the program may use the microphone,** which for macOS is every sound card's input. Without that the
    modem would hear silence. If it was refused, the gateway says so and where to allow it.

## Evidence

- Tests with a CoreAudio made up of C functions, with the real C part: the ring, the times, the volumes, a card in use, pulled out or changed,
  the pairing. They run on Linux and macOS.
- CI on macOS, with CoreAudio itself and a virtual sound card that plays back what it is given: frames of the modem both ways with their
  times within the declared bounds, the card kept from another program, the volume set and read back, and two whole gateways with emulated
  radios that exchange messages. CoreAudio left out 42 ms of a burst there once, before that was noticed (point 6).

## Limits

- **No real sound card was tried on macOS.** How a card's driver names it, which delay it states and how its volumes behave is not known.
- CoreAudio has no documented way to switch off a card's automatic gain. On a card that has it, it stays as it is.
- Macs with Intel processors have no library.
- macOS may ask about the microphone again for each program that Pyrsos is started from.
