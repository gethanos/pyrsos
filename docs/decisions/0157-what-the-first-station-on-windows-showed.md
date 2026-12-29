<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0157 What the first station on Windows showed

- Task: T7.24
- Status: accepted
- Wire impact: none

## Context

On 2026-12-29 a whole station ran on Windows with the G90. Installation, setup, the level check, calls, Stop, Ctrl+C and a USB cable
pulled during a transmission worked. The operator found the following.

- The dial, touched by mistake, paused the station with a session open. Only turning it back to the exact frequency let the session go on;
  every button on the page ended it.
- The check of the transmit level showed Stop also when nothing was being sent, and he could not tell what it would do.
- Setup asked for the PTT method on its first page, although the gateway chooses it.
- The window, closed during a transmission, stayed open for some seconds. The station's record breaks off at the start of that transmission,
  2.7 s long, without its end: the gateway had stopped working before, and Windows ended it. The cause is not proven. The likely one: a
  click in Windows' terminal selects text, and the terminal then takes no output until a key is pressed. The gateway wrote its log there
  from its event loop, which also releases PTT. A program without that log, closed in the same way, was given its time and used it.
  *Corrected in 0158: the cause was another one, a lock of Windows.*
- A transmission ended only after the open pages were closed, which can take three seconds.

## Decisions

1. **"Back to" and the frequency** is a button on the page while the dial or the mode is elsewhere. The gateway sets the radio to where
   Pyrsos works, a session's frequency included, and reads it back. An open session goes on, within its usual limits. `POST
   /api/v1/radio/back`, for an operator. The gateway still moves nothing by itself (0119, point 16).
2. **In the level check, "Stop transmitting" is there while the radio transmits,** and "Close" otherwise.
3. **The PTT method is under Advanced in setup,** with its note on RTS and DTR (0094). The profile chooses it.
4. **When the gateway ends, the radio's side ends at once,** at the same time as the pages and not after them. *Corrected in 0158: PTT is read back
   again before the port is closed.*
5. **The gateway never waits for its terminal.** A thread of its own writes the log there. It keeps up to 1,000 lines for a terminal that takes
   nothing, and says how many it left out. The web server's warnings go the same way. The PTT test unkeys whatever its terminal does.

6. **The G90's profile keys by RTS** in place of CAT. It was shown on the G90, on Linux and on Windows, that the radio then returns to
   receive when the gateway is killed; with CAT it stays in transmit. Setup writes the method into the
   station file, so a station that is set up already keeps its own.

## Limits

- What stopped the gateway was not observed directly. Point 5 removes one way for it, shown in tests with a pipe that nobody reads; the
  window closed during a transmission is to be tried again on Windows.
- With a cable that has no PTT on RTS, a G90 set up by the profile does not transmit at all. The operator then chooses CAT under Advanced;
  the radio's checklist there says so.
- "Back to" was tried on an emulated radio with Hamlib's own `rigctld`, not on a real one.
