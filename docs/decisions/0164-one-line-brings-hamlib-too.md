<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0164 On Linux, the one line brings Hamlib too

- Task: T7.25
- Status: accepted
- Wire impact: none

## Context

The one line that installs a station on Linux stopped when Hamlib or git was missing, and said how to install it. On Windows the installer
has everything in it (0162).

## Decisions

1. **`tools/try.sh` installs git, and Hamlib for a station, from the distribution, if they are missing.** It knows `apt-get`, `dnf` and
   `pacman`. With another package manager it stops and says what is missing, as before.
2. **It shows each command first, and `sudo` asks for the password.** If nothing is missing, nothing is asked. All the rest runs as the user.
3. **The demo needs no Hamlib and does not install it.**

## Limits

- The user is not added to the group of the serial ports. The script says how, as before.
