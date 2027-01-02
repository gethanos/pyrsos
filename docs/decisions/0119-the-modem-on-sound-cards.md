<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0119 The modem on sound cards in the gateway

- Task: T7.8
- Status: accepted
- Wire impact: none

## Context

A modem that plays through a sound card brings a second thing that can go on transmitting besides
PTT: the sound. Of all early ends of a transmission, only the watchdog told the modem to stop. After an
emergency stop, a radio fault or an adapter fault in the middle of a burst, PTT was released, the modem
played on to the end, and the burst was reported to the transport as sent.

## Decisions

1. **Only the link profiles of the adapter.** A station that offers, accepts or announces a link profile
   its adapter does not have is refused before it starts (`gateway/link.py`).
2. **One rule for every early end of a transmission,** in one place in the transmit controller, whatever
   ends it: the watchdog, an adapter fault, a job that the modem fails or breaks off, a radio fault, an
   emergency stop, a shutdown, a key command that fails or returns too late. In one step PTT is released by the most direct path and the modem is told to stop.
   The radio is then unkeyed by the normal command and PTT is read back, and the grant holds the radio
   until that is over. The burst counts as not sent, unless it had completed on the air before (decision
   0079 point 4). The controller's written lifecycle has the rule in full.
3. **The sound stops in the same step as PTT.** Sound left playing could key a radio on VOX, or go out
   under the next transmission.
4. **A key command that returns, or fails, after its grant has ended** may have keyed the radio after the
   release. PTT is released and read back once more, transmission is inhibited until recovery, and no
   sound is played.
5. **What follows an early end depends on its cause,** as before: the watchdog and an adapter fault do not
   inhibit transmission by themselves, a radio fault does until the radio is verified, and an emergency
   stop does until the operator recovers the station (decision 0096), whatever the transport has to
   repeat.
6. **Recovery waits for the readback.** Within the second and a half that the readback of a stopped
   transmission takes on a real radio, the operator's recovery is refused as `radio_busy`.

7. **The card is reached through ALSA's own library,** loaded with `ctypes` as codec2 is, and opened itself,
   not through a sound server. When the device under a sound server's stream was removed, playback went
   on without an error, on another device.
8. **The card is found by its identity,** its place in the USB tree and its name as setup saved them. Its
   number is looked up each time. A card that is missing, that is another one, or that cannot be told
   from a second one is not used, and nothing takes its place. `alsa:NAME` names any other device.
   *Changed in 0141: when the only card of its name is in another USB port, the operator is asked.*
9. **Formats.** 16-bit sound in one or two channels at 48 or 44.1 kHz, without conversion by ALSA. Both
   channels of a stereo card play the same, and the left one is heard. A card without such a format is
   refused, with what it offers. One filter in NumPy converts both rates to the modem's 8 kHz and back:
   flat for every mode of the profile, images and aliases 55 dB down or more.
10. **One thread moves the sound,** and the modem stays on the event loop. Playback never stops: it is
    silence between bursts, with 80 ms kept ahead of the card.
11. **The end of a burst** is known from the card's position, the frames written less those it has not
    played. It is reported once the position has passed the last sample by the device's uncertainty, 20 ms
    until T7.10.
12. **What goes wrong.** The device is lost when a call fails and it cannot be prepared again, when it
    stands still for 200 ms during a burst, and when nothing is captured for a second. The event loop
    watches for the last two, because the thread may hang in the driver, and because a device that
    stands still can report that everything was played. A burst during which playback runs dry fails and
    the device goes on. Captured sound that was not read in time reaches the receivers as silence and the
    busy detector not at all, since silence would become its noise floor.
13. **A tune may be asked for on any frequency** (decision 0127). The operator is licensed and names the frequency, and
    bands change and differ by country, so no list limits it. `tuner.bands` is gone: setup no longer asks
    for it, and a station file that still has it starts as before, with one line in the log. A request
    has no upper limit either: the radio says what it can do, and its refusal is shown. Everything else
    about a tune stays as decision 0090 has it.
14. **Before keying, everything is looked at again.** Reading the dial and keying take time over CAT. The
    dial is read, then every check is made once more, the channel's included, and only then is the radio
    keyed. A channel that was busy before the key command, and is reported so only while the command is
    out, ends the grant at once, without sound. What is heard after the key command does not count,
    since a radio that goes over to transmit changes it. A burst that was taken and not keyed goes back
    into the queue (decision 0122).
15. **The operator owns the radio** (decision 0127) and chooses the frequency Pyrsos works on, whatever it is: no list, no
    refusal and no warning, since the operator is licensed and bands differ by country. "Use this
    frequency" makes the dial's frequency the working one, and the store keeps the choice over a restart.
    Bursts are authorized there, within the modem's passband above the dial, and nowhere else.
16. **A dial elsewhere pauses the station.** That is a state of its own, neither a fault nor an inhibit, and
    needs no recovery. Nothing is keyed, and what is heard is not taken for the station's. It goes on by
    itself when the dial is back. *Added in 0157: the operator can have the gateway set it back.* *Added since: besides the bands, the list has "Custom:", where the operator types any frequency or takes the one that the radio has. While he has one of his own, or is choosing it, and no session is open, the page says only where the dial is, and offers no way back. The station still waits until he takes the new one.* A station whose operator has not chosen yet is paused as well. Pyrsos
    never follows or moves the dial by itself, except for a tune the operator asks for. *Changed in 0133: a session's QSY moves it too.* A tune leaves the
    dial where it was made, so the station may be paused after it.
17. **A session does not come along to another frequency.** Choosing one with a session open says so and
    needs the operator's word that it ends. It ends without a frame, since its peer is not there (decision
    0128). While paused, a session is kept within the limits it has.
18. **A burst's end is reported as soon as the radio is being unkeyed,** not after the readback, since the
    transport's waits run from there. Nothing keys before the readback is over.
19. **A burst that the modem refuses after the radio was keyed for it counts as failed,** which has a limit,
    rather than going back into the queue, which has none.
20. **The gateway's modem.** `[modem] kind = "datac"` in the station file, which setup writes (decision 0132), on a
    radio reached through `rigctld`. It answers calls by itself only with `modem.accept_calls = true`,
    and sends no beacons.
    *Changed in 0139: the page asks the operator, and has the choice to answer automatically.*
    *Changed in 0148: the operator can turn beacons on.*
21. **A card that cannot be opened leaves the gateway running** and the modem unavailable, with the reason
    in the log, the events and Status: missing, another one, in use and by which program, without a usable
    format, or lost. It is tried again after 1, 2, 4 and up to 30 s. A codec2 library that is missing
    stops the gateway at start.
22. **At a shutdown** a transmission under way ends early by the one rule, and PTT is read back before the
    card and the radio are closed.
23. **A transmission may last its burst and 300 ms more** for the sound to reach the radio and its end to be
    sure; the watchdog ends it there. Provisional until T7.10.
24. **One port** joins the runtime, the controller and the modem in the simulator and on a real radio
    (`gateway/stationport.py`).

## Evidence

- Each cause ends a burst on the simulated modem and on Pyrsos-DATAC in the bench: PTT released, the
  burst reported as not sent, and on Pyrsos-DATAC the sound stopped in the same step. The simulated modem
  cannot stop a burst it has begun, so only the report changes there.
- Each cause stops the modem once and has PTT read back once; a PTT that then reads keyed is held for the
  operator.
- A key command that returns or fails late, with the readback of the first end finished or still
  running.
- After an operator's stop, a session with a record to send keys nothing for two minutes, and goes on
  after the recovery.

- The sound device on scripted streams, each fault of point 12, and both rates, mono and stereo.
- Two modems in real time through a sound server's virtual devices, which ALSA opens by name: frames cross
  both ways with their times within the declared bounds, and a server that dies or freezes during a burst
  fails it within 0.6 s.

- The controller on a radio that takes time: a channel that becomes busy while the dial is read or the key
  command is out, a dial that moved or cannot be read, each fault meanwhile. The port: what goes back into
  the queue, a late key that plays nothing, PTT released before the transport hears of the end.
- Two whole gateways in real time, through virtual cards and Hamlib's real `rigctld` on emulated radios:
  messages both ways through the REST API. A card that disappears or freezes during a transmission: PTT
  released within a second, the burst not sent, the card opened again and the next call made. A dial turned
  away and back, a frequency chosen and kept over a restart, a missing card, and a gateway stopped during
  a transmission.
- A burst of which any sound was played is reported as failed and never as not keyed, whatever ended it:
  the watchdog, a stop, a lost radio or card, sound run dry, a shutdown.

## Limits

- No real sound card was opened, and nothing was shown on a radio: that is T7.10.
- The event loop is the one place that releases PTT. If it hangs, only the operating system or the radio
  does.
- With PTT by CAT, a gateway that is killed leaves the radio keyed (decision 0089). With PTT on RTS or DTR
  the line drops.
- A dial turned during a transmission is noticed only after it: the radio is not asked anything then.
