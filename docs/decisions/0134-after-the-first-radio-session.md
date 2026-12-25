<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0134 After the first session with the modem on a radio

- Task: T7.10
- Status: accepted
- Wire impact: none

## Context

The modem ran on a real radio for the first time on 2026-12-25: a Xiegu G90 with a USB sound card, the results in
`docs/radios/xiegu-g90.md`. The station keyed, paused, stopped and recovered as designed. What did not fit was the
levels, and some of what the page said:

- At the transmit level of 30 percent an unchecked station drove the radio about 5 dB past the level at which it limits
  its power. The right level was 10 percent. A percent of a card's volume says little: on this card 3 percent is
  36 dB below the loudest, 10 percent 33 dB and 30 percent 26 dB.
- The radio gives sound to the card only in its data modes. In any other the card hears silence, and the page told the
  operator to check his audio cable.
- The page said "Transmit ready" with the sound card gone, and "The channel is busy" during the station's own call.

## Decisions

1. **The transmit level goes in decibels.** The gateway asks ALSA how loud the card plays at each percent. A card that
   does not say is taken to have a range of 40 dB, as the modem's own level has.
2. **An unchecked station plays 36 dB below the card's loudest,** or at the lowest step above silence for a card with a smaller range.
   This replaces the 30 percent of decision 0132. It can be too low to be heard far away: Status and the end of setup
   say that the level was not checked.
3. **The check climbs by 3 dB,** which doubles the power of a radio that does not limit it, so that the operator sees
   the difference on a meter that swings. Until the radio shows any power it climbs by 6 dB. The level kept is still
   the one before the last that raised the power. If the first burst is at the limit already, the check starts
   again 12 dB lower.
4. **The level belongs to the power the radio is set to.** The page says so before and after the check: a radio set to
   other power needs a new one.
5. **An antenna will do for the check.** The statement asked is that an antenna or a dummy load is connected,
   as for the opening of the port, because the frequency is the operator's own choice (decision 0127). The page says that the
   bursts do not wait for a clear channel. The PTT test of setup, a carrier of some seconds, keeps its dummy load.
6. **The receive level is judged only where the station works:** on its frequency and in its mode. What was heard elsewhere is
   forgotten when the station goes on. Before a band is chosen the page says that the level follows that choice.
7. **The gateway turns the receive level up with a margin,** to -50 dB and not only past the -60 dB at which
   sound counts as too quiet.
8. **"Transmit ready" means all of it:** the gateway answers, the radio does and the modem runs. Otherwise the
   page says which one is missing, or nothing while it has no connection to the gateway.
9. **During the station's own burst** the page says "Transmitting", and the channel is not called busy.
10. **While the station is paused by the dial or the mode, each further change is told,** so that the page shows the
    radio as it is, with what the operator has to set.
11. **Each transmission has a line in the log** when it is over: the frequency, how long PTT was keyed and
    whether it ended by itself or what cut it. Tunes have had theirs since decision 0090.
12. **Setup's checklist stays** until the operator goes on to the station.
13. **The sound card is shown by the name of its USB device,** since ALSA's own name for it is often only "Device". The
    station file keeps ALSA's name.
14. **Tune is a button beside the band,** for a radio whose tuner Hamlib can start. Pressing it is the operator's
    permission, so setup no longer asks, and `[tuner] kind` is `"auto"` unless the station file says otherwise: `"none"`
    takes the button away, and `"builtin"` stops the start of a station whose radio has no such tuner. It tunes on the
    frequency Pyrsos works on. It is refused while the radio is elsewhere, since a tune sets the dial.
    On a busy channel the page offers the tune once more, as "Tune anyway" (decision 0130). A session waits for its
    end. Nothing but the button or the API starts a tune.
15. **A radio's profile may give the power of its tune** (`tune_w`), which the page shows: the radio uses it whatever its
    power setting.

## Limits

- The new levels were worked out from the readings of one station and have not been tried on it yet.
- A tune with the radio in its data mode has not been tried on hardware. If the radio changes its mode for it, the station
  pauses until the mode is back.
- Hamlib offers a tune for a model, not for the radio at hand: without the tuner fitted, the tune fails or does nothing.
- Setup opens the serial port for its connection test, and the station opens it again. An interface that clicks the radio's
  relay as its port opens does so twice.
