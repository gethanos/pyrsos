<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0158 Closing the window on Windows

- Task: T7.24
- Status: accepted
- Wire impact: none

## Context

The second session with the G90 on Windows, on 2026-12-29 with 0157, showed the radio return to receive at once when the window was
closed during a transmission. The station's record told more:

- After the transmission was cut, the record ends without "the radio's port is closed". The gateway had not finished.
- In one start the modem was not ready for a minute and a half, until the operator stopped the gateway, and nothing said why.

**The cause of the first,** and of the gateway that stood still in 0157: when a window is closed, Windows runs the program's handler and holds
a lock meanwhile. The gateway's handler waits there while the gateway shuts down. The gateway took the handler back during its
shutdown, which waits for the same lock, so both waited until Windows ended the program. Shown by calling Windows' own routine for it.

Also found: since 0157 the end of the radio's side was itself cut short once the pages were closed, so PTT was released but not read
back before the port was closed.

## Decisions

1. **The handler for the window is given to Windows once and never taken back.** It tells whichever part of the gateway runs.
2. **The end of the radio's side is asked for once.** PTT is read back, the sound card is closed, then the radio's port.
3. **A sound card's driver that does not answer within ten seconds is a fault that the page and the log show,** with what to do: unplug the
   card and plug it in again. The gateway goes on waiting for the driver, since a call to it cannot be taken back.
4. **Calls to the driver run on threads that do not keep the program from ending.**

## Evidence

- Windows' own routine, called by a test on Windows: the old code stands still, the new one ends in its order.
- A whole gateway in real time, ended with a transmission under way: PTT read back, the card closed, the port closed, in this order.

## Limits

- Why the driver did not answer on 2026-12-29 is not known. Point 3 makes it visible.
- The corrections were not tried with a radio yet.
