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
   ends it: the watchdog, an adapter fault, a radio fault, an emergency stop, a key command that fails or
   returns too late. In one step PTT is released by the most direct path and the modem is told to stop.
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

Not shown on a radio: that is T7.10.
