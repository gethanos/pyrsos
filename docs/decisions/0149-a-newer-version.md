<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0149 A newer version, and the page's own fonts

- Task: T7.19
- Status: accepted
- Wire impact: none

## Context

An operator had no way to learn from the gateway that there is a newer release. The gateway works without internet and sends nothing
by itself, and both have to stay so.

The page named fonts that the computer may or may not have, so it looked different on each, above all in Greek. Devices with a token
were listed by name only, and an operator could not tell which of them were in use.

## Decisions

1. *Changed in 0150: the daily look is on until the operator turns it off.*
   **The gateway looks for a newer version when an operator presses "Check for a newer version"** under Status, or once a day if he
   turns that on. It is off until then, and the choice holds over a restart. The daily look takes place while an operator has the page
   open: with nobody there, there is nobody to tell.
2. **It asks GitHub for the project's list of releases and says nothing about the station:** no callsign, version or setting. GitHub sees
   the address that the request comes from.
3. **The highest version number in the list counts.** From the answer the page takes the numbers alone; the address of the release notes
   and the command to update are the gateway's own.
4. **No answer is no fault.** The page says that it could not check, and nothing else changes. A daily look is tried again after an hour.
5. **It installs nothing.** An update stops the station, so the operator does it, with the command that the page shows.
   *Added since in 0162: or with the new installer.*
6. **The page brings its fonts:** IBM Plex Sans, IBM Plex Mono and Source Serif 4, from the gateway itself, under the SIL Open Font License.
   The browser keeps them for a week; everything else of the page still comes anew each time.
7. **The list of devices says when each token was made and last used,** in days. The gateway writes the use down once an hour at most, and a
   store that fails does not keep a device out. Of tokens made before this, the first use is the first after it.
8. **A beacon waits for the ten minutes after a restart too** (decision 0148, points 2 to 4). When the last one was on the air is kept in
   the store. The wait is never longer than ten minutes, since the clock of a computer without internet can be wrong.

9. **The page says when the last beacon was on the air,** and asks again soon after the next one is due. It says when one could not be sent.

## Limits

- 0.3.0 and earlier releases do not look for newer versions.
- The command installs the current state of `main`, which can be newer than the release.
