<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0180 A station starts without its radio

- Task: T7.37
- Status: accepted
- Wire impact: none

## Context

A radio whose port could not be opened stopped the gateway at its start (0052, point 3; 0089, point 5). A radio that was unplugged while the gateway ran did not: transmission was inhibited and the
radio was opened again once it was back (0089, point 2). So an operator whose radio was not connected had no page, and with it no messages, maps, apps or settings, none of which needs a radio.

## Decisions

1. **A radio that is not connected does not stop the gateway.** Its port is not there: the serial device of the station file does not exist or, on Windows, no device with its identifier or its name
   is connected. The gateway starts, serves its page, and its connection manager looks for the radio as it does after an unplugging, after pauses that double up to 30 seconds.
2. **Transmission is inhibited meanwhile,** as `radio_absent`, by the fault path of the transmit controller. The controller is made before the radio is opened and the radio is not healthy, so no
   request is granted and no key command is sent. PTT is not reported as released, since there is nothing to read it from.
3. **The inhibit is lifted as for any radio that comes back** (0089, point 3): the radio answers, and PTT reads back released. One that reads keyed is `ptt_stuck`, is released again, and waits for the
   operator (0096).
4. **An unplugged radio is told apart from one that does not answer.** While the port is gone the reason is `radio_absent`, and the page asks for the cable. With the port there and no answer it is
   `radio_fault`, or `radio_check` at the start, as before.
5. **The rule on RTS (0085, point 12) is asked before each opening,** not only at the start, because whether the port belongs to the radio itself can be seen only once it is there. A port that must
   not be opened is not opened, whenever it appears.
6. **Everything else still stops the start:** a station file with a fault, a store that cannot be opened, a port that is in use, that this user may not open or that must not be opened, a missing
   Hamlib, and a tuner that Hamlib cannot start.

## Limits

- Tried with Hamlib's `rigctld` and an emulated radio, with PTT by RTS and by CAT. Not tried with a real radio.
- A wrong device name that was written into the station file by hand looks like a radio that is not connected. The log names the device.
