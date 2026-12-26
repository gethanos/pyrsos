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
2. **The page has two areas.** The page is the gateway's: the station, its transmitter, its levels and its
   status. Pyrsos-IM is an application with an area of its own on it, with the band, the stations and the
   conversations. What concerns the station is not asked in the application's area, and the other way round.
3. **The operator names the radio and gives the callsign; the gateway chooses the rest.** Setup's checklist goes on
   with the running station, each line once it is true: the modem ready, the receive level set, listening. What an
   operator may want to change is under Advanced, which is closed.
4. **The band is the one choice left.** Pyrsos-IM proposes a calling frequency for each band from 160 to 10 m
   (`apps/im/calling.py`), and choosing one is choosing where to work. The gateway then sets the radio's dial and its
   mode and reads both back. They are proposals (decision 0127): "Use the dial's frequency" works anywhere, and
   another application proposes its own.
5. **On 30 m the modem keeps to its robust mode,** whose signal is narrower, for as long as the station works there by
   the choice of that band. The dial's frequency brings no such limit.
   *Changed in 0137: to its narrow modes, which are narrower still.*
6. **The mode** is the data mode on upper sideband (Hamlib's PKTUSB), or USB for a model without one.
   `modem.radio_mode` names another, `"USB"`, or leaves the mode alone, `"keep"`. A radio that takes the data mode and
   reports it as USB is left in it.
7. **What reads back counts,** for the dial and the mode, and not the radio's answer to the command, since some radios
   answer with an error and obey (decision 0090). A radio that does not go to the frequency leaves Pyrsos where
   it worked. One that does not take the mode is left in its own, and the operator is told which: Pyrsos works there
   all the same.
8. **Another mode pauses the station** as another frequency does, and it goes on by itself when the radio is
   back in the mode. The mode is kept with the frequency. It is read every two seconds with the radio's health, and
   not before each burst.
9. **Levels.** There are two: what the card plays to the radio and what it captures. They are the card's own
   volumes, set through ALSA's mixer. A card without a playback volume gets a quieter modem instead, and one
   without a capture volume is set at the radio. The card's automatic capture volume and the playing of its input to
   its output are switched off, since both would spoil the modem's sound.
10. **The gateway finds the receive level** from what it hears: 10 percent of the volume at a time, up while the sound is
    too quiet and down while it is too loud. Once it is good it is not raised again, and lowered only for sound that
    stays too loud for half a minute, so that neither a silent band nor a strong station moves it. If the card can be
    turned no further, the operator is told what to change on the radio.
11. **The transmit level starts low,** at 30 percent, and nothing is asked: the station works, and Status says that the level
    was not checked. It is kept with the station and never in the radio's profile, because the card, the cable and the
    radio's own settings all count, and two radios of one model need not agree.
12. **The check of the transmit level** is offered in Status and takes a minute or two. The modem sends bursts into a dummy load, each
    louder than the last, and after each the operator says whether the radio's power rose. When it no longer does, the
    radio limits the sound, and the level is the last one from which the power still rose. The question is about the
    power because every radio shows it, while ALC meters differ in their scale and in the way they move. If the first
    bursts are at the limit already, the check starts again from far below, in smaller steps.
13. **A test burst** is one burst of the modem in its robust mode, sent by the station itself under a grant of the
    transmit controller. It needs the statement that a dummy load is connected, passes a pause and a busy channel as
    the operator's own act (decision 0130), and is ended by Stop and the watchdog like any other. A level
    that is tried holds for its burst alone. The burst carries the callsign and is no frame of the protocol, and the
    transport does not hear of it.
14. **The gateway does not read the radio's meters.** A command to the radio during a transmission could delay the
    release of PTT by CAT (decision 0089). Where a radio's readings and their delay are known from hardware, the check
    can do without the question.
15. **In a terminal,** with the gateway stopped, `set_levels.py` does the same as the page.

## Limits

- Nothing here was shown on a real card or radio: that is T7.10. The start of 30 percent, and the limits of
  "too loud" and "too quiet", are provisional until then. On some stations 30 percent may be too loud, or give little
  power: only the check tells.
- One transmit level serves every band. A radio that needs another on some band is set for the most sensitive one.
- The calling frequencies have not been tried on the air.
- A radio that reports a data mode as USB, or cannot report its mode, is taken at its word.
- A change of mode less than two seconds before a burst is not seen before it.
- A level that was set stays set in the card for other programs too.

*Changed in 0134: the transmit level starts 36 dB below the card's loudest and the check climbs in decibels, into an antenna or a dummy load (points 11 to 13). The receive level is judged only where the station works, and is turned up with a margin (point 10).*

*Changed in 0140: the check asks for the power in watts and ends where the radio begins to limit (point 12), and its burst is one block, on a narrow channel too (point 13).*
