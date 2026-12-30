<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0166 Packages for Debian, Ubuntu and Raspberry Pi OS

- Task: T7.26
- Status: accepted; not yet run with a radio
- Wire impact: none

## Context

On Linux a station was installed with one line in a terminal (0164). It fetches uv, Python and the packages from the internet, and starts in
the terminal. Many operators run Debian, Ubuntu or Raspberry Pi OS, whose way to install a program is a package.

## Decisions

1. **`pyrsos_VERSION_amd64.deb` and `pyrsos_VERSION_arm64.deb`.** Each has a Python for Linux, the packages of `uv.lock` and Pyrsos with its
   modem library, in `/opt/pyrsos`, apart from the Python of the system.
2. **Hamlib and ALSA's library come from the distribution,** as dependencies. Hamlib has to be 4.5 or later, the oldest whose answers were
   tried here: Debian 12, Ubuntu 24.04 and Raspberry Pi OS from 2023 on have it.
3. **Three icons** (0165), and **the command `pyrsos`** for a terminal and for a computer without a screen: the station, the demo, setup, the
   level, the PTT test, the report and the tokens.
4. **The serial port.** A udev rule lets the user who sits at the computer use USB serial ports. The user who installs the package also joins
   the group `dialout`, which a login over SSH needs, from the next login on. The package says so.
5. **It is not installed, or removed, while Pyrsos runs:** the station may be transmitting.
6. **The station file, the store and the record stay in the user's folder,** where the one line put them.
7. **An update is the package of a newer release.** There is no repository for `apt`, so `apt upgrade` does not update it.
8. **Between releases the version has the time and the commit,** so that each package is newer than the one before.
9. **`tools/installer/deb.py` builds both** on one computer, from parts named with their SHA-256. CI installs each on its own architecture and
   uses it. A release gets them with the installer for Windows (0162).

The one line stays for other distributions.

## Evidence

- On Ubuntu 24.04, x86-64, `tools/ci/deb_smoke.py`: installed with `apt`, the station's icon, a second start, an installation refused while
  the station ran and done after it, the end on the page, the demo, and the removal.

## Limits

- **No station has run from it with a radio yet.** On a Raspberry Pi it has not run at all; CI runs it on another computer of that architecture.
  *Changed since: a station with a G90 has run from the arm64 package on a Raspberry Pi (docs/radios/xiegu-g90.md). The amd64 package has not run
  with a radio.*
- 64-bit systems only.
- It is not signed.
