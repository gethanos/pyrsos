<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0121 ARDOP as a test modem

- Task: after T7.6 (the second open modem of decision 0117 point 4)
- Status: accepted
- Wire impact: none. One experimental link profile ID is taken

## Why

Pyrsos-SIM and Pyrsos-DATAC have much in common: an MTU of 124 bytes or more, several frames in a
burst, and a busy detector faster than the listen period. A transport tested on them alone may depend
on that. ARDOP differs in each: 64 bytes, the smallest MTU the specification allows; one frame in a
burst of 4.4 s; and a channel reported busy 330 to 550 ms after a burst starts.

## Decisions

1. **ARDOP is a modem of the tests.** It is never offered to operators. No package of Pyrsos imports
   `adapters/ardop`, and an import contract in CI keeps it so. The tests bring it to the simulated
   station of 0117 themselves; `PYRSOS_STATIONS=ardop` selects it.
2. **ID 0x8003, "Test-ARDOP", is registered as experimental,** so that nothing else takes it. This note is
   its definition. No document defines it for use on the air. It exists only in the tests.
3. **One mode, the robust one:** the ARDOP frame type 4PSK.200.100, one Pyrsos frame of 1 to 64 bytes in a
   burst of 4.44 s, 300 Hz wide (99% of the power). The faster frame types need rate control to be of use
   on fading channels, and a test modem does not.
4. **The modem of ardopcf is used as a library,** not its program. `tools/ardop/build.sh` builds it from
   commit e27af04 (MIT licence) without the parts that open a sound device, a serial port, a file or a
   socket, and refuses a library that could. It has no PTT. Its source is not in this repository.
5. **Three behaviours of its receiver are switched off,** because the adapter contract promises exact frames
   and no combining: it joined a failed frame with the next of its type; for 20 s after a frame it searched
   only near that sender's frequency, and missed stations 10 Hz away; and it hid a frame that repeated the
   last one.
6. **The library is built in the nightly only.** Pull requests do not depend on another project's
   repository: there, and wherever the library is missing, its tests skip. In the nightly job a missing
   library is a failure.
7. **The nightly runs the station tests on it** as on Pyrsos-DATAC, except one named below.
8. **What modems that work on sound have in common is one part,** `adapters/sound.py`: the queue of jobs,
   the job on the `AudioDevice`, and the events. Each modem says what a job sounds like and what the
   sound means.
9. **The waits of the shared station tests follow the link profile.** A test says how long bursts take to
   cross on the simulated modem, and `waits` in `tests/sim_runtime.py` stretches it by the airtime of the
   modem's robust burst. On the simulated modem nothing changes. `run_until` fails when its time is over;
   before, it went on as if the event had come.

## Results

| Tests on ARDOP | Runs | Result |
| --- | --- | --- |
| Two gateways over fading, a link lost for six minutes, both stopped dead and started again (K05) | 8 seeds | every message delivered once |
| Session scenarios S01 to S10 | 20 seeds | pass |
| Records, QSY and the M5 scenario | 4 seeds | pass |
| Station tests of the catalogue, QSY runtime and shared channel tests | 1 seed | 51 of 52 pass |

**A record that takes many fragments is slow.** With one frame in a burst the transport first asked for an
acknowledgement after every fragment, and R04, R07 and R10 did not pass. Decision 0124 lets it send four
fragments between two polls: a record of 1,500 bytes on a clean channel takes 276 s, before it 432 s, and
the three tests are in the nightly run. R07 and R10 send three fragments on every modem now. Their 600
bytes were three on the simulated modem and 14 on ARDOP, where they took as long as the tests wait.

**A session does not always move off a busy channel.** In the shared channel test another pair keeps the
frequency occupied about 80 % of the time while a session is asked to move. In 4 runs with other seeds two
sessions moved. One move was given up and its session stayed up. In the last run all three commits
were lost, the initiator moved alone and came back, the attempts to resume met other bursts, and the
session ended. Of 26 QSY frames 12 met a burst of the other pair, 9 of them one that started within 333 ms
of their own, less than ARDOP takes to report a busy channel. The adapter contract has no field for the
delay of a busy detector, so the transport cannot allow for it.

**One test is left out of the nightly run:** `test_what_was_heard_on_the_old_frequency_does_not_count_after_a_retune`
in `tests/sim/test_shared_channel.py`. It waits for the busy detector's delay in the adapter contract (T7.7,
decision 0123). *Changed in 0123: the delay does not go into the contract, since the transport cannot make up for
it, and the test stays out.*

## Limits

- Everything here is simulation. Nothing was measured on a radio, and nothing is meant to be.
- ARDOP estimates no signal-to-noise ratio for a data frame, so none is reported.
- The library keeps its state in global variables, so each modem loads a copy of its own.
