<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0179 Maps with roads, for the apps

- Task: T7.35
- Status: accepted
- Wire impact: none

## Context

An app has no internet (0168) and is at most 1 MB. The coastlines, borders and towns that fit in it show who is where. They do not show a road, and teams in the field are guided by roads. A
map of a region with its roads has some tens of MB, and has to be there when the internet is not.

## Decisions

1. **The gateway keeps the maps,** as files in the folder `maps` beside its database, and any app may ask for a part of them (`tile`). So each map is there once, for every app and every
   device that opens the page. An app still reaches nothing outside.
2. **The format is PMTiles 3 with vector tiles,** one file for a region, of which a tile is read without reading the rest. It is published, and other programs make and read it. The gateway reads it
   and cuts a region out of a larger file with code of its own (`gateway/mapfile.py`): no dependency is added.
3. **The data is that of OpenStreetMap,** under the ODbL, as Protomaps prepares it. Who shows a map names the contributors: the gateway gives the text to the app, and shows it where a map is got.
4. **The operator gets a map in** *Status*, *Settings*, *Maps*: around a locator, which is his station's unless he writes another, 25 to 200 km to each side. He sees first how large it is, and
   nothing of it is got before he agrees. The gateway reads the directories of the large map and then only the parts of it that are in the region, one after the other. It takes the levels up to 14, where
   a tile is about 2 km wide and has every road and path; the app draws closer pictures from that.
   An app may ask the page to open that place (`get_map`), after the operator has pressed a button in it, and is told when a map has come or gone.
5. **It is an extra and not a need.** It happens only when the operator presses the button. The server then learns the computer's address on the internet and the region, and the page says so. All
   else works without a map, and with one it needs no internet again.
6. **Another file may be put into the folder by hand,** for a computer that never has internet.
7. **A map is written under another name until it is whole.** One that was broken off leaves nothing. 200 MB of the disk stay free. A file that is damaged or is no such map is left out, with a
   line in the log.
8. **The demo has it too,** with one folder for both stations.

## Limits

- Getting a map was tried with a server in the tests. It was not tried with that of Protomaps.
- Protomaps may move its files or end its service. A file made in another way then goes into the folder.
- The station map, which has its own station in the middle and every direction true, shows no roads.
- A map is as old as the day it was got. The gateway does not renew it by itself.

*Added since: a map of 25 km around KM17UX was got from Protomaps, and EmComm Map shows its roads.*

*Added since: the gateway itself notices that a map came, went or was replaced, and tells every page with the event `maps.changed` (users and operators). Before, only the page on which the operator
did it told its app, and an app that was open on another page kept what it had found.*

*Added since: an app is told the area of each map, and may give a locator with `get_map`. So EmComm Map says when the place on the screen is in none of the maps, and offers one for it.*

*Clarified since: a map that is got or removed on the page is told at once. A file that is put into the folder by hand is noticed the next time a page or an app asks for the maps, such as when
Status is opened or an app is opened again.*
