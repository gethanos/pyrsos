<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0095 Windows on real radios before the field tests

- Task: platforms (Guide 2), between M7 and M8
- Status: accepted
- Wire impact: none

## Context

The Guide placed the gateway on a real radio on Linux first and on Windows after M8, the RF
trials. The field tests need many stations, and many of the operators who can take part run
Windows; with Windows after M8 they could not join them.

The station parts on `main` depend on Linux in three places:

1. **The PTT release path.** The gateway owns the radio's serial port with `HUPCL` set, so the
   PTT line drops however the process ends, and `rigctld` reaches the radio through a
   pseudo-terminal relay (decision 0087). Windows has neither; 0087 point 6 leaves Windows to
   another route.
2. **`rigctld` ending with the gateway.** On Linux it is started with a parent-death signal
   (decision 0089).
3. **Discovery.** USB identity and the pairing of a radio's serial port with its sound card are
   read from Linux sysfs (decision 0084), and step 4 of the verification procedure (decision
   0091) uses sysfs to take a USB device away.

What a Windows serial driver does with RTS and DTR when a port opens, closes, or loses its
process is not known for the radios Pyrsos supports, and nothing on real hardware is called safe
until it is shown on hardware. The maintainer's station (Xiegu G90, CH340 interface) can be
connected to a Windows computer as well as to the Linux one.

## Decisions

1. **Windows on real radios comes before M8, after Linux.** M7 runs on Linux as planned. The
   Windows work follows it, and M8's field tests take Linux and Windows stations on the same
   terms.
2. **Scope.** Everything a Linux station has when M7 closes: discovery by Windows device
   identity, following the rule for devices a platform can renumber (Guide 4.1); the serial
   port and the PTT release path; `rigctld` ending with the gateway; station setup in the
   terminal and in the browser (decision 0094); the PTT test; the gateway next to the radio,
   with the built-in tuner; the modem and level calibration from M7; and a Windows form of the
   verification procedure in `TESTING.md`. Where Windows cannot behave as Linux does, the
   difference is stated in a decision note and in `TESTING.md`.
3. **Hardware measured first.** During M7's hardware tests, in the same sitting, the
   maintainer's station is moved to the Windows computer and measured: RTS and DTR when the
   port opens, when it closes, when the process holding it is killed, and when the USB
   connection is lost; and whether a process the gateway starts can be made to end with it. The
   measurement scripts stay outside the repository, and their results are recorded in the
   decision note that designs the Windows path. The design follows the measurements.
4. **Verified on both platforms in one session.** Before M8, one commit is verified on the
   maintainer's station in one sitting: the full verification procedure on Windows, and the
   Linux checks repeated on the same commit. The release for the field tests is cut only from
   a commit that passed both. Until then, Windows is unverified on hardware and documents say
   so.
5. **CI.** The Windows radio code is tested on `windows-latest` wherever it can run without
   hardware, like the demo (gate 11).
6. **macOS** stays a development platform.
   *Changed in 0182: a station runs there, not checked with a radio.*
