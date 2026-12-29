<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0156 A gateway that runs for months

- Task: corrections after release 0.3.0
- Status: accepted
- Wire impact: none

## Context

A gateway is meant to run for months. Lists of what happened grew for as long as the program ran. The transport's alone took about 0.4 MB a
day in simulation, and stations last heard long ago stayed in memory. The setup in the terminal wrote into the station file itself, so with
`--force` a full disk could leave half a file. And the gateway did not notice when its modem or its connection manager ended by a fault of
the program: its page went on, with nothing behind it.

## Decisions

1. **What is kept only for operators and tests has an upper limit** (`pyrsos/recent.py`): the transport's notes, log, results and what it
   received, the transmit controller's log, the modem's, the sound card's and the inbox's. The store and the station's record (0147) keep
   what must last.
2. **A station is forgotten after the retention time,** a day, with the measures of its signal, when the next station is heard. The list of
   stations already left it out then.
3. **A session that ended leaves no timers.** Each timer armed has a number of its own, so one that was cancelled can never be taken for a
   later one.
4. **The setup in the terminal writes the station file in one step,** as the setup in the browser does (0094). With `--force` the old file
   stays until the new one was read back, and is then replaced.
5. **The gateway ends as a whole when the modem's or the radio's side breaks off.** Neither ends by itself: a radio that does not answer and
   a sound card that is gone are waited for, as before. What is left is a fault of the program, after which nothing more is known about its
   state. The gateway then stops transmitting, reads PTT back, closes the port, writes the fault with its traceback in the log and exits
   with status 1. It does not start again by itself.

## Evidence

- Tests that fail without each of these corrections.

## Limits

- No station has run for months yet; the limits are shown by tests, not by such a run.
