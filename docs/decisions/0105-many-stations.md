<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0105 Many stations, with and without QSY

- Task: T6.6
- Status: accepted
- Wire impact: none

## Context

Running many stations on one channel found a defect that two stations never reach.

## Decisions

1. **A closed session sends no data.** A station whose recovery budget ran out closed its
   session while the peer, still connected, kept sending records. In the 120 s a closed session
   lingers to answer a DISCONNECT (spec 9.3), those records reached its record receiver, which
   acknowledged them: data after CLOSED, against invariant 7. Once a session is closed, a frame
   or duplicate for it now reaches only the session machine. A test with two stations makes the
   same happen and fails on the old code.
