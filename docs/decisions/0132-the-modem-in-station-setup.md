<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0132 The modem in station setup

- Task: T7.9
- Status: accepted
- Wire impact: none

## Context

The modem runs on a sound card (decision 0119), and until now an operator had to write its section of the
station file by hand, put the radio into its data mode and find the levels himself. Calibrating the
transmit level needs the modem's own sound (decision 0088).

## Decisions

1. **Setup turns the modem on,** without a question: with a sound card chosen it writes
   `[modem] kind = "datac"`. It leaves the modem out, and says why, when there is no card, the card does not both play and
   capture, PTT is by VOX, or the computer lacks what the modem needs, which it names with the command that
   installs it. In the terminal another sound card than the paired one can be chosen, as in the browser.
2. **The radio's mode is set with the frequency.** "Use this frequency" sets the radio's mode for the
   modem, reads it back, and then reads the dial. The mode is the data mode on upper sideband (Hamlib's
   PKTUSB), or USB for a model without one. `modem.radio_mode` names another, `"USB"`, or leaves the mode alone,
   `"keep"`. A radio that takes the data mode and reports it as USB is left in it.
3. **A radio that does not take the mode** is left in its own, and the operator is told which. Pyrsos works there
   all the same: the operator chose to (decision 0127).
4. **Another mode pauses the station** as another frequency does, and it goes on by itself when the radio is
   back in the mode. The mode is kept with the frequency. It is read every two seconds with the radio's health, and
   not before each burst.
5. **Levels.** There are two, in percent: what the card plays to the radio and what it captures. They are the card's own
   volumes, set through ALSA's mixer. A card without a playback volume gets a quieter modem instead, and one
   without a capture volume is set at the radio.
6. **Whenever a level is set, the card's automatic capture volume and the playing of its input to its output are
   switched off:** both would spoil the modem's sound.
7. **The levels are kept in the store** beside the station file, and set again each time the card is opened,
   whatever another program did to the card. Until they were set, a card that plays louder than 30 percent is turned down to that.
8. **Calibration runs in the station itself,** with the modem, the card and the transmit controller that every
   transmission uses: on the gateway's page, and with the gateway stopped in `set_levels.py`. The level captured is
   shown with advice. For the level transmitted, the operator sends test bursts and watches the radio's power and ALC.
9. **A test burst** is one burst of the modem in its robust mode. It needs the statement that a dummy load is
   connected, passes a pause and a busy channel as the operator's own act (decision 0130), and is ended by Stop
   and the watchdog like any other. It carries the callsign and is no frame of the protocol. The transport
   does not hear of it.
10. **The gateway does not read the radio's ALC.** A command to the radio during a transmission could delay the
    release of PTT by CAT (decision 0089).
11. **The page leads a new station to its first call:** the frequency, then the levels, until both are done.

## Limits

- Nothing here was shown on a real card or radio: that is T7.10. The start of 30 percent, and the limits of
  "too loud" and "too quiet", are provisional until then.
- A radio that reports a data mode as USB, or cannot report its mode, is taken at its word.
- A change of mode less than two seconds before a burst is not seen before it.
- A level that was set stays set in the card for other programs too.
