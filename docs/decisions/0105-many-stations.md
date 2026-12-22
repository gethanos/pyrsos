<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0105 Many stations, with and without QSY

- Task: T6.6
- Status: accepted
- Wire impact: none

## Context

T6.6 puts ten or more stations on one channel, with simultaneous beacons and requests, hidden
terminals and capture, and runs each seed twice, with and without QSY, so that the two runs
differ only in what the protocol does. The T6.7 report is built from these runs. Running them
found a defect that two stations never reach, and two checks that measured the wrong thing.

## Decisions

1. **A closed session sends no data.** A station whose recovery budget ran out closed its
   session while the peer, still connected, kept sending records. In the 120 s a closed session
   lingers to answer a DISCONNECT (spec 9.3), those records reached its record receiver, which
   acknowledged them: data after CLOSED, against invariant 7. Once a session is closed, a frame
   or duplicate for it now reaches only the session machine. A test with two stations makes the
   same happen and fails on the old code.
2. **The scenario.** Twelve stations in six pairs share the discovery frequency, beacons on.
   Each initiator calls its responder within 30 s of the others, so requests collide; in two
   pairs the responder calls back at the same moment (glare). A path between the two stations
   of a pair is always audible; any other path is audible with a chance of 0.7, so hidden
   terminals occur, and each path has its own signal-to-noise ratio between 5 and 25 dB, so
   capture occurs. Each pair sends five records each way over 25 minutes. With QSY, each
   initiator moves its session 90 s after its call to a working frequency of its own, 5 kHz
   apart. At 30 minutes every session is closed, and the stations run 30 minutes more.
   *Corrected in 0108: the move comes 90 s after the pair connects, not after its call.*
3. **One plan, two runs.** Everything is drawn from the scenario's own stream before the run:
   the paths, the calls, the records and the moves, and the waits before calling again. A pair
   whose setup failed calls again after its next drawn wait, as an operator or application
   would, and a record waits in its station's outbox until its session is connected with a
   channel open. Those two follow what the protocol did; nothing else does. The channel's draws
   are keyed by path and send time (decision 0097), so the runs with and without QSY share them.
   *Corrected in 0108: the move follows what the protocol did too, 90 s after the pair connects.*
4. **What each run checks.** Invariants 1, 2 and 5 to 7 of spec 14.3, and over the whole capture
   the checks of the QSY scenarios: no burst while a radio settles, no discovery frame that
   announces a station or opens a session off the discovery frequency, no burst refused as not
   permitted, no station stranded. CI runs 20 seeds in each mode, the nightly job 2,000.
5. **What a run keeps for T6.7.** Every record submitted, when, and when its station started
   it; the runtimes' own record results and received records; the calls made per pair; and the
   capture.
6. **Invariant 7 counts from keying.** The capture times a burst from when it is on the air,
   which in Pyrsos-SIM is 50 ms after the radio was keyed. A DISCONNECT keyed 33 ms before its
   session closed went on the air 17 ms after, and nothing can recall a keyed burst. The check
   now treats a burst that starts within the PTT-on time after the close as keyed before it;
   anything keyed later is still caught.
7. **Only permission refusals.** The QSY scenarios' check that the radio refused no burst
   counted every refusal. With twelve stations the transmit controller also refuses for a busy
   channel, which only delays a burst. The check now counts only the refusals that mean a burst
   outside what the station may use: a channel profile not authorized, or a band.
8. **The channel forgets.** A reception is judged when the arrival ends, against what overlapped
   it, so nothing that ended longer ago than the longest burst can matter again. The longest
   Pyrsos-SIM burst, eight 256-byte frames in the robust mode, takes about 56 s. Once a minute
   of true time the runner lets the channel forget what ended over 120 s before. A test runs two
   hours of the twelve stations with forgetting on and off: the captures are the same, and the
   channel keeps only the last minutes.
