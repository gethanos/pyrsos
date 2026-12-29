<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0155 A station on Windows

- Task: T7.24, part of Windows on real radios (decision 0095)
- Status: accepted; no whole station has run on Windows with a radio yet
- Wire impact: none

## Context

The radio's port, PTT and sound work on Windows (0152 to 0154). The gateway around them still needed Linux where it starts and ends, where
it knows its operator, and where it opens to the local network; and there was no installation of a station.

## Decisions

1. **The gateway ends in its own order on Windows too,** a transmission first: on Ctrl-C and Ctrl-Break, and when its window is closed, the
   user logs off or Windows shuts down. Windows gives a program some seconds after the last three; the gateway uses them.
2. **The operator at the same computer needs no token, as on Linux** (0145). Windows' table of connections names the program that calls,
   and that program its user. Another user's program, one of Windows itself, or one that cannot be asked, is not the operator.
3. **The addresses shown for other devices are those of interfaces that lead to a router,** or all if none does. Windows' switches for
   virtual machines lead to none.
4. **No other program can take the port while the gateway is open to the local network.**
5. **Hamlib is brought by the installation:** version 4.7.1 from Hamlib's own release, checked against the SHA-256 written in the script,
   into the user's own `%LOCALAPPDATA%\Pyrsos`. The gateway takes that one before any other. One older than 4.6 is refused, since it
   does not reach every radio (0153).
6. **One line installs a station,** as on Linux: `tools/try.ps1` with `station`. It installs and updates Pyrsos, and starts setup in the
   browser until there is a station file. The page names this line for updating on Windows. *Added since in 0162: an installer.*

## Evidence

- The whole gateway with Windows' Python under Wine: started from a station file with Hamlib 4.7.1's `rigctld.exe` on an emulated radio, PTT
  read back, signed in without a token, ended with the port closed.
- Tests of each point on Windows in CI. CI also installs a station with the one line and asks the Hamlib it brought for its version and for
  a radio's settings.
- The script with PowerShell 7 on Linux: the first installation, and a second one that updates.

## Limits

- **No whole station has run on Windows with a radio yet.** That test closes this task. *Added since: one has, with a G90
  (docs/radios/xiegu-g90.md); 0156 to 0161 correct what it showed.*
- Windows asks whether to let the gateway through its firewall when it is opened to the local network; it is reachable only if the operator
  allows it.
- The gateway does not keep the computer from sleeping.
- There is no Hamlib for Windows on ARM in this installation, and no modem library for it (0151).
