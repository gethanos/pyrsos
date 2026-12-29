<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0156 A gateway that runs for months

- Task: corrections after release 0.3.0
- Status: accepted
- Wire impact: none

## Context

A gateway is meant to run for months. Lists of what happened grew for as long as the program ran. The transport's alone took about 0.4 MB a
day in simulation, and stations last heard long ago stayed in memory. The setup in the terminal wrote into the station file itself, so with
`--force` a full disk could leave half a file.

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

## Evidence

- Tests that fail without each of these corrections.

## Limits

- No station has run for months yet; the limits are shown by tests, not by such a run.
