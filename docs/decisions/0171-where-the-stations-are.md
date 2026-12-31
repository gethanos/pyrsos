<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0171 Where the stations are

- Task: T7.28
- Status: accepted
- Wire impact: none. The locator of a beacon is in the specification (5.7) and was not used by the gateway

## Context

A beacon may carry a Maidenhead locator. The gateway sent none (0148 point 9) and did not keep those it heard. An app knew only the stations with
a session, so one that shows who can be heard, and where, could not be made.

## Decisions

1. **The operator may give his locator,** under the switch for the beacons. It is empty until he does. The station's beacons then say it, and nothing
   else of the station does. It has 4 to 10 characters, as he writes it: 4 name a square of about 100 by 200 km, 6 one of 5 by 10 km. The choice holds over a
   restart, and an empty field takes it out of the next beacon.
2. **A beacon with a locator is longer:** 35 or 37 bytes in place of 29 for a callsign of six characters. On Pyrsos-DATAC it goes in 2.5 s in place of 1.4 s, about every 13
   minutes.
3. **The gateway keeps the locator of each station it hears,** for as long as it lists the station, from its last beacon. A beacon without one takes it
   away. `GET /api/v1/stations` has it.
4. **Every app is told who was heard:** callsign, locator, whether the station still counts as there, and when it was heard. It is told the locator of its own
   station too. What is heard is on the air for everyone, and the operator chooses his own locator for others to see. Apps still get no internet.
5. **`demo/station-map.html` is an example of an app that sends nothing.** Its own station is in the middle and north is up, so that every distance and direction from it is
   true. The coastlines and borders are in the file, 58 KB, from Natural Earth, whose maps are in the public domain; `tools/apps/coastlines.py` writes them. Without a locator of the station
   it asks for one, which stays in the app. It is on at both stations of the demo.

A map with tiles from the internet cannot be an app (0168 point 2).

## Limits

- Only a station with its beacons on and a locator given appears on the maps of others. Release 0.4.0 sends none.
- A borderline is as Natural Earth draws it, and says nothing about whom a place belongs to.
- Not tried on a radio.
