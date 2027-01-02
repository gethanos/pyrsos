<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0184 An app for macOS

- Task: T7.39, the third part of a station on macOS
- Status: accepted; not checked with a radio
- Wire impact: none

## Context

The gateway had the radio's port (0182) and the sound (0183) on macOS, and ran there from its source alone, in a terminal. An operator on a
Mac expects an app that is dragged to the Applications folder. The page opened to other devices on Linux and Windows only, and on macOS
every user of the computer counted as the operator.

## Decisions

1. **`Pyrsos-VERSION.dmg`, a disk image with `Pyrsos.app`, for Macs with Apple chips.** The app has a Python for macOS, the packages of
   `uv.lock`, Pyrsos with its two libraries, and Hamlib. It needs no internet and no other program. Its parts are made for macOS 11 or later.
2. **A small program in C is what macOS starts,** `tools/installer/mac/app.c`. It holds the flame in the Dock and its menu: the page, the report,
   the log, the demo, and Quit. The station and the demo are processes of their own, the same that the icons start on Windows and Linux
   (0162, 0165). What macOS allows, such as the microphone, it allows to Pyrsos.
3. **The station runs for as long as the flame is there.** Closing the browser does not end it. Quit, and the end of the session, ask it to
   end as Ctrl-C does (0155) and wait for it: PTT is released and read back, then the port is closed. Ending it on its page ends the app. When
   the app is killed, the station notices and ends in the same order. A click on the flame opens the page.
4. **The Mac does not fall asleep by itself while Pyrsos runs,** and does not slow it down in the background. The screen may go dark.
5. **Before the Mac sleeps all the same, by its lid or its menu, the station ends,** and it starts again when the Mac wakes. USB can lose
   its power in a sleep, and a radio keyed by CAT would go on transmitting. An open session is lost.
6. **Hamlib 4.7.1 is compiled from its source** when the app is built, by the compiler that also makes the modem's library, without the drivers
   for radios that need USB itself. The gateway takes it before any other.
7. **The app is signed without a certificate.** macOS refuses it once, and the operator allows it in System Settings. TESTING.md says how. Since
   such a signature is a new one for each version, macOS asks about the microphone again after an update.
8. **The station file, the store and the record are in the user's folder,** as on the other systems, and the log in
   `~/Library/Application Support/Pyrsos`. An update is the app of a newer release, put in the place of the old one. Removing the app leaves
   those files there.
9. **The page opens to the local network on macOS too** (0146). The addresses it shows are those of interfaces that lead to a network: none of
   a VPN, a virtual machine or macOS' own links to other devices.
10. **Only the user the gateway runs as needs no token on the same computer** (0145). macOS tells a program which connections the processes of
    its own user have. A connection that is not among them belongs to somebody else.
11. **`tools/installer/mac.py` builds the app.** What it fetches is named with its SHA-256. Any computer can put it together; signing it and
    making the disk image need macOS. CI builds it for every change, installs it and uses it. A release and the nightly build get it. The
    source of Hamlib is in `sources.zip` beside them.

## Evidence

- CI on macOS, `tools/ci/mac_smoke.py`: copied out of the disk image, its signature checked before and after use; the modem, CoreAudio and Hamlib
  answer; a click starts the station and a second one starts no other; Quit and the page end it in its own order; a killed app leaves no station;
  the demo. The gateway's tests of its port pass with the Hamlib of the app and an emulated radio.
- The program in C was run on Linux with a stand-in for Cocoa: the end of the station before a sleep, its start after it, and Quit in between.

## Limits

- **No station has run from it with a radio or a real sound card.**
- The sleep of a real Mac, the question about the microphone and the refusal of the unsigned app are not shown by CI.
- No Macs with Intel processors.
- It does not install updates by itself.
