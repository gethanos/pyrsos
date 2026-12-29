<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0086 Station setup on a real station

- Task: station setup (Guide 4.1, after the first public release)
- Status: accepted
- Wire impact: none

## Context

The setup wizard of 0085 was run on a station: a Xiegu G90 reached through a CAT cable with a
WCH CH340 serial chip on the COMM port, a separate C-Media USB sound card, a Raspberry Pi and
Hamlib 4.6.2, at 1 W.

## Findings

1. **The wizard worked through.** It read 310 models from Hamlib 4.6.2, leaving out 3 lines it
   could not read; it found the cable and paired the sound card; the search found the G90 and
   its profile; the connection test read the frequency, the mode and PTT released; the station
   file was written and read back.
2. **The cable keys the radio on RTS.** With the port held open for some seconds: RTS high keyed
   the G90 for the whole time, whatever DTR did, and closing the port ended the transmission;
   RTS low transmitted nothing, whatever DTR did. DTR has no effect on this cable. A process
   killed while keyed and a cable pulled while keyed were not tried.
3. **Holding the lines low works, and leaves a moment at port open.** With RTS set low, opening
   the port at most clicked the radio's transmit relay, without its transmit indicator; whether
   it clicked varied from one opening to the next. That is the moment between the port opening,
   which raises the lines, and the line being set low (0085, points 5 and 11). The same short
   key-up happens on this station when other software opens the port through Hamlib.
4. **The description "None".** Hamlib answers `None` for a radio that gives no description, and
   the wizard showed it as one.
5. **Pairing by a shared hub.** The sound card was paired because it shares a USB hub with the
   cable. It was the right card here, but on some computers, a Raspberry Pi among them, every USB
   port shares one hub, so such a pairing says little.
6. **The antenna question.** An operator without an antenna or a dummy load who knowingly accepts
   a key-up of a moment could not answer the question truthfully.
7. **Three model lines left out.** Hamlib 4.6.2 lists FLRig and Thetis with a manufacturer and
   no model name, and the Philips/Simoco PRM8060 with a backend version of two dots
   (`20231002.0.0`); the parser refused all three. The station's output also showed the status
   before the macro name. The Hamlib source explains it: the list is built with the macro name
   and the status passed in swapped positions and printed swapped back, in 4.6.2, 4.6.5 and the
   development branch, so every release prints the status first and the two never run together.
   0085, point 3, said 4.6 prints the macro name first; that was wrong.

## Decisions

1. **The G90 profile** asks the operator to choose the PTT method `rts` when the CAT cable keys
   the radio on RTS, because the line drops when the port closes, which the operating system
   also does when the gateway process ends (Guide 4, release path 3). That holds only while the
   port's `hupcl` setting is on, the Linux default; with it off, a line stays as it was when the
   port closed, keyed included. The default stays `cat`, since other cables have no PTT line. *Changed in 0157: the
   profile chooses `rts`.*
2. **The connection test** treats Hamlib's `None` as no description.
3. **The wizard** says when a sound card was paired only by a shared hub, and asks the operator
   to check it. A card on the radio's own USB device needs no such note.
4. **The antenna question** becomes "Is an antenna or a dummy load connected, or do you accept a
   key-up of a moment without one". It still needs a typed answer with no default, and the
   wizard still asks for an antenna or a dummy load first.
5. **For T5.8.** Every opening of the port can key some interfaces for a moment, so the gateway
   opens it at start and again only to recover from a failure: the connection manager checks the
   radio over the open connection and never reopens the port on a schedule or as a routine
   reconnect. Before keying through a serial line, the gateway makes sure the port's `hupcl`
   setting is on, so that the line drops when the port closes. The hardware-in-the-loop test of
   T5.8 shows the drop for a process killed while keyed and for a cable pulled while keyed.
6. **The model list is read in the one layout every release prints:** the status before the
   macro name. A model may have no model name, and its label is then its manufacturer; a
   backend version may have more than one dot. The reading of the macro name first, apart or run
   together, is removed: no release prints it, and such a line is now counted and left out like
   any other line of another shape.
7. **The profile stays unverified.** The test confirmed the Hamlib model, the CAT rate and the
   PTT readback, not the turnaround or the duty-cycle fraction, which need transmitting (T5.8).
8. **Evidence.** The three lines of Hamlib 4.6.2 read as printed on the station; a line with
   the macro name first counted and left out; the description `None` shown as none; the hub
   note shown for a card paired by a shared hub and not for one on the radio's own USB device;
   the new antenna question with no default and `--yes` unable to answer it; the G90 checklist
   line.

*Corrected after measuring the port opened through rigctld: finding 3 holds for a port opened directly. Hamlib sets `rts_state` and `dtr_state` only after a pause of 50 ms that follows opening and setting up the port (`serial_open` in 4.6.2 and the development branch); on this station a trace showed one opening and RTS cleared 54.5 ms after it, and the G90 then transmitted for about a second. The wizard and TESTING.md say a short key-up of up to about a second.*

*Changed in 0087: the gateway owns the port and keeps `HUPCL` set itself (decision 1 and point 5), because Hamlib clears it; the G90 checklist says so.*
