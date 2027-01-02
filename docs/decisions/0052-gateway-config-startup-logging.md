<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0052 Gateway configuration, safe start-up and logging

- Task: T5.4
- Status: accepted
- Wire impact: none

## Decisions

1. **One station file, read whole first.** `gateway/config.py` reads one TOML file: station,
   radio, audio, tuner, limits, store, log, Pyrsos-IM. It is read and checked completely
   before anything is opened. A file that cannot be read in full, an unknown section or key,
   a missing value, a wrong type or a value out of range stops the gateway, and every problem
   is reported at once. Relative paths are taken from the file's directory.
2. **Devices found again** (decision 0018, Guide 4.1). Serial and audio devices are saved by a
   stable identifier with their name beside it; when the identifier is gone, the device with
   that name is used only when exactly one present device has it.
3. **Start-up in order** (spec 13.3): station file; logging; store; radio and audio; PTT
   released and verified; the radio answers; only then the runtime, whose discovery frames
   wait out the start-up silence. A failure up to opening the radio stops the gateway, and a
   bad station file opens nothing at all. PTT is released with the normal command and, if it
   does not read back released, by the most direct path the radio offers; a PTT that still
   reads keyed, or a radio that does not answer, leaves the gateway running with transmission
   inhibited and the fault logged. *Changed since in 0180: a radio that is not connected does not
   stop the gateway either.*
4. **No blind replay** (G02). Transmit queues live only in memory, so nothing queued before a
   restart goes out again by itself; a message the outbox was sending becomes Pending retry
   and is sent again only through a new session, with its UID.
5. **Logging** (decision 0018). The first line names the version and the git commit (from
   `PYRSOS_COMMIT` in a packaged build, otherwise from git). Timestamps are UTC with
   milliseconds; JSON Lines on request; the file is rotated at its size cap with a set number
   of old files. A persistent fault (radio, audio, adapter) is logged once when it starts and
   once when it clears, with its duration.
6. **A clock ahead of the stored halves** (spec 4.2). *Corrected in 0053: a forward jump smaller than the horizon went undetected and could shorten a half's quarantine by up to the jump; Session ID halves no longer use the wall clock at all.* A clock more than the horizon ahead of
   the newest stored Session ID half cannot be told from a station that was off that long, so
   the stored times are not trusted: every stored half gets a full horizon from the restart.
   This replaces the earlier plan to refuse sessions in that case: keeping some thousands of
   halves out of 65,535 costs nothing, while refusing sessions would have cost a day after
   every long break. A clock behind the stored times was already safe.
7. **Pruning by stored time only.** *Replaced in 0053: halves leave the store only when their horizon passes in a running gateway.* At start-up the store drops halves older than the newest
   stored one by more than the horizon. It compares stored times with each other, never with
   the clock, so a wrong clock cannot make it drop a half too early.

*Corrected in 0070: a release command or read-back that raises leaves the gateway inhibited, never released.*
