<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0162 An installer for Windows

- Task: T7.25
- Status: accepted; not yet run on Windows with a radio
- Wire impact: none

## Context

A station on Windows was installed with a line in PowerShell, which fetched git, uv, Python, Pyrsos and Hamlib from five places, and was
started with the same line. That needs the internet and some ease with a terminal. An operator on Windows expects one file, and an icon.

## Decisions

1. **One file, `Pyrsos-Setup.exe`, with everything in it:** Python for Windows, the packages of `uv.lock`, Pyrsos with its modem library, and
   Hamlib. It needs no internet, no administrator and no other program.
   *Changed since: the version is in the name of the file, and between releases the commit too.*
2. **For one user, always into `%LOCALAPPDATA%\Programs\Pyrsos`.** It changes no path, no other Python and no other Hamlib. The gateway
   takes the Hamlib in there before any other.
3. **The Start menu has three icons.** *Pyrsos* starts the station and opens its page in the browser, or the page alone if the station runs
   already. The demo opens its two pages. The report packs the station's record (0147) and shows the file.
4. **There is no window but the browser.** While the station runs, a flame stands beside the clock, with a menu: the page, the report, the log
   and Exit. A notification at the start says that the station goes on when the browser is closed. What the gateway logs goes into a file,
   `%LOCALAPPDATA%\Pyrsos\station.log`, with the one of the start before beside it. A failure is said in a message, with its last lines.
5. **Exit ends the station as Ctrl-C does in a terminal,** in its own order (0155): a transmission first, PTT read back, then the port. The
   same happens when Windows logs off or shuts down: it is kept waiting until the station has ended, for as long as it allows, and tells
   the station before Hamlib's program, which a release by CAT needs.
6. **A new station takes the first free port from 8080 on.** Setup needs no code (0163).
7. **An update is the same file again,** of a newer release. It replaces the program and refuses while Pyrsos runs. The page says so in
   place of the line for the terminal (0149).
8. **The station file, the store and the record stay in the user's folder,** where the line in PowerShell put them. A station set up that way
   goes on. Removing Pyrsos leaves them there and says so.
9. **`tools/installer/build.py` builds it on Linux with NSIS.** What it fetches is named there with its SHA-256; the packages have theirs in
   `uv.lock`. CI builds it for every change, installs it on Windows and uses it. When a release is published, a workflow builds it from the
   release's tag and adds it to the release.
10. **The sources of Hamlib and libusb are beside it,** as `sources.zip`: their licences ask for that. `LICENSES-parts.txt` names every part.
11. **It is not signed.** Windows warns of a file from an unknown publisher when a browser fetched it. TESTING.md says so.

The line in PowerShell stays, for `main` and for who develops.

## Evidence

- With Windows' programs under Wine: installed, started, a second start, an installation refused while the station ran and done after it, the
  installed Hamlib asked for a radio's settings, the demo, Exit from both, and the removal. `tools/ci/installer_smoke.py` does the same on Windows in CI, and
  asks for the modem too, whose NumPy does not run in this Wine.

## Limits

- **No station has run from it with a radio yet,** and the end by a real shutdown of Windows is not shown. A test tells the icon's window what
  Windows would.
  *Changed since: a station with a G90 has run from it on Windows 10, and Exit during a transmission ended it in its order
  (docs/radios/xiegu-g90.md). The end by a shutdown of Windows is still not shown.*
- Windows may hide the flame behind the arrow beside the clock.
- Without a terminal nothing else shows that the station runs once the browser is closed, and it may answer calls and send beacons.
- 64-bit Windows 10 and 11 only.
- The driver of the radio or its cable is not in it.
- It does not look for updates by itself beyond what 0149 does, and installs none.

*Added since: a library that is still held, by a program that has just ended or by a virus scanner, is tried for 5 seconds before the
installer asks whether Pyrsos runs.*
