<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0171 Where the stations are

- Task: T7.28
- Status: accepted
- Wire impact: none. The locator of a beacon is in the specification (5.7) and was not used by the gateway

## Context

A beacon may carry a Maidenhead locator. The gateway sent none (0148 point 9) and did not keep those it heard. An app knew only the stations with
a session, so one that shows who can be heard, and where, could not be made.

## Decisions

1. **The operator may give his locator,** next to his callsign when he sets up the station, in the browser or in a terminal (`--locator`), and later in *Status*, *Settings*,
   *Station*. It is the station's and not Pyrsos-IM's, so it is not on the front page. It is optional. The button with the pin beside the field fills it in from the position that the browser gives, when he presses it and
   lets the browser. Without a GPS receiver the browser asks a service on the internet, so the field can always be typed in. A position known to within 5 km gives 6 characters, to within
   100 km gives 4, and a rougher one none. Browsers give it only over HTTPS or on the gateway's own computer; elsewhere the button is not shown. The station's beacons then say it, and nothing
   else of the station does. It has 4 to 10 characters, as he writes it: 4 name a square of about 100 by 200 km, 6 one of 5 by 10 km. The choice holds over a
   restart, and an empty field takes it out of the next beacon.
   The switch for a QSY inside the band (0170) is there as well. *Settings* is the name of what was *Advanced* in *Status*.
2. **A beacon with a locator is longer:** 35 or 37 bytes in place of 29 for a callsign of six characters. On Pyrsos-DATAC it goes in 2.5 s in place of 1.4 s, about every 13
   minutes.
3. **The gateway keeps the locator of each station it hears,** for as long as it lists the station, from its last beacon. A beacon without one takes it
   away. `GET /api/v1/stations` has it.
4. **Every app is told who was heard:** callsign, locator, whether the station still counts as there, and when it was heard. It is told the locator of its own
   station too. What is heard is on the air for everyone, and the operator chooses his own locator for others to see. Apps still get no internet.
5. **`demo/station-map.html` is an example of an app that sends nothing.** Its own station is in the middle and north is up, so that every distance and direction from it is
   true. The coastlines and borders are in the file, 58 KB, from Natural Earth, whose maps are in the public domain; `tools/apps/coastlines.py` writes them. Without a locator of the station
   it asks for one, which stays in the app. It is on at both stations of the demo.
   *Moved since in 0172: it comes with every gateway, as `gateway/stationapps/station-map.html`.*
   *Added since: a callsign, on the map or in the list, puts that station in the middle, with distances from there; once more, or* All, *goes back.
   A house marks the operator's own station. The names of countries and cities are in the file as well, 58 KB, in English and in Greek, from Natural Earth by
   `tools/apps/placenames.py`: countries with a code in ISO 3166, and cities where the picture is close enough.*
   *Changed since: the map tells the locator of any place, as the browser on many a Linux computer finds no position. A town or a locator is found by its name, and a place
   that is pressed goes to the middle. It goes as close as 20 km, with coasts and borders of Natural Earth at 1:10 million (243 KB) and 25,000 towns of GeoNames (511 KB, CC BY 4.0,
   named under the map), chosen so that there are some everywhere. Without a locator of the station it shows the world. It gives the gateway no locator: the operator writes it in* Status.

A map with tiles from the internet cannot be an app (0168 point 2).

## Limits

- Only a station with its beacons on and a locator given appears on the maps of others. Release 0.4.0 sends none.
- A borderline is as Natural Earth draws it, and says nothing about whom a place belongs to.
- Not tried on a radio.
