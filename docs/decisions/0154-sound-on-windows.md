<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0154 Sound on Windows

- Task: T7.23, part of Windows on real radios (decision 0095)
- Status: accepted
- Wire impact: none

## Context

The modem's sound goes through the station's own sound card, opened by the gateway itself (decision 0119), and its levels are the
card's volumes (0132). Both used ALSA. Windows has WASAPI for the sound and its endpoint volumes for the levels.

## Decisions

1. **The card is opened in exclusive mode.** No other program plays through it meanwhile, so a notification of Windows does not go on
   the air, and Windows changes neither the sound nor its rate. A card that another program has for itself is refused with that reason,
   and so is one whose exclusive use is switched off in Windows, or whose input Windows' privacy settings keep from programs.
2. **The device of 0119 stays as it is.** ALSA and WASAPI are two streams under it, with the same formats: 16 bits, one or two channels,
   48 or 44.1 kHz.
3. **Where a burst is comes from the card's clock,** which says how much it has played, and not from what is left in the buffer.
4. **Playback keeps 80 ms ahead of the card,** as on Linux. What is captured can wait 200 ms. If it waits longer, it is let go and
   reported as missed, and the card is not stopped for it: that would hold up playback as well.
5. **Playback has run dry when the sound that was written cannot have lasted until now.** The driver's own numbers do not always say so.
   A transmission during which that happens fails, as in 0119.
6. **The sound's thread stops the card, not the event loop.** Windows returns from that call only after about as long as the buffer is.
   The event loop goes on, so the release of PTT does not wait for it.
7. **Levels are the card's own volumes,** in percent of their range in dB. Windows' software volume has no effect in exclusive mode, so for
   a card without a volume of its own the modem's sound is made quieter, as on Linux.
8. **Automatic gain is switched off, and the input is not played to the output,** whenever a level is set, as in 0132. The card's parts are
   read from Windows: every way into the output that starts at an input is muted, unless a program's sound takes the same part.
9. **The gateway's clock on Windows is the precise one.** The usual one moves in steps of about 16 ms there.

## Evidence

- Tests with COM objects made up from tables of functions: formats, a buffer the card wants in steps, sound that runs dry, a card pulled
  out or in use, volumes, and the parts of a card. They run on Linux and Windows.
- A C-Media USB sound card (USB 0d8c:0012) on Windows 10: opened for 48 kHz, stereo to play and mono to capture. Its clock moved with
  every look, at most 5 ms ahead of an even pace and 0.4 ms behind. Ten bursts of 3 s were whole, and measured 2999 to
  3000 ms. A stop took 0.2 ms of the event loop's time and lost no captured sound. Volumes were read back as set, automatic
  gain went off, the input's way to the output was muted. The card pulled out while it played was noticed and opened again afterwards.
- The same card showed points 4, 5, 6 and 9: with 80 ms for both, stopping the card lost captured sound, and starting capture again let
  playback run dry; after a standstill of 300 ms its driver did not say that playback had run dry. Point 5 was made after that and is
  shown in the tests only.

## Limits

- One sound card was tried. A driver may refuse exclusive mode or the length of a buffer.
- No burst of the modem has gone through a radio from Windows yet.
- ALSA's names (`alsa:NAME`) mean nothing on Windows.
