<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0165 Icons on a Linux desktop, and an end on the page

- Task: T7.26
- Status: accepted
- Wire impact: none

## Context

On Windows an icon starts the station without a terminal, and the flame beside the clock ends it (0162). A Linux desktop often has no place
for such a flame. A station that nothing can end may answer calls and send beacons.

## Decisions

1. **What an icon started can be ended on its page,** under **Status**, and in setup: **End Pyrsos**. It ends as with Ctrl-C (0155). The page
   then says that Pyrsos has ended, and does not try to connect again.
2. **Only on the gateway's own computer** (0145): from another device nobody could start it again.
3. **What a terminal started ends in the terminal.** The page does not offer it there, since a gateway under a service or over SSH is
   looked after where it was started.
4. **The same on Windows,** beside the flame's Exit.
5. **On a Linux desktop the icons do what they do on Windows,** without a flame. A notification says that the station goes on when the
   browser is closed, and how to end it. The log is `~/.local/state/pyrsos/station.log`. A second start opens the page alone.

## Limits

- A desktop without notifications shows nothing at the start but the page.
