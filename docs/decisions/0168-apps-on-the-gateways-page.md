<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0168 Apps on the gateway's page

- Task: T7.28
- Status: accepted; made in steps, see below
- Wire impact: no frame changes. The identity of point 5 is a channel parameter of the application (spec 5.7), defined here. The
  text of spec 15.3 changes (point 24)

| Step | | Points | State |
| --- | --- | --- | --- |
| 1 | Transport: channels opened and closed while a session runs | 5 and 7 to 9, as far as the transport goes | done |
| 2 | Gateway: the apps and their data | 5 to 16, without the page | done |
| 3 | Gateway: the box, and the apps on the page | 1 to 4, and what the page says and asks | done |
| 4 | Gateway: the airtime | 17 to 23 | done |
| 5 | An example app and a guide for developers | 24 and 25 | done |

A gateway without a modem has no apps and answers `no_apps`.

## Context

The transport serves any application, but the gateway offers Pyrsos-IM only. A developer who wants another one has to change the
gateway. The gateway controls a transmitter, so code from others must not run inside it, and an application must not be able to occupy a
frequency.

## Decisions

### The app and its box

1. **An app is one HTML file** of at most 1 MB, with its scripts, styles and pictures inside, and a block of JSON that names it: name,
   version of the release, application profile and its version, identity (point 5), author, licence. An operator adds it from a file.
   *Added since in 0172: some come with the gateway, under an open licence that is compatible with the AGPL, and are not removed.*
2. **It runs in the browser, in a sandboxed frame,** with an origin of its own that is no address. The policy sent with it allows nothing but
   its own scripts, by their hash, its styles, and pictures inside the file. The gateway's page allows frames from the gateway only, so
   that the frame cannot move to another address. The gateway puts a line at the start of each script that removes WebRTC, which the policy
   does not stop.
3. **It speaks with the gateway's page only,** by messages. The page gives it: the station's callsign, the stations with a session, sending a
   record, the records that came, the outcome of those it sent, the airtime left, and a small store for its own settings, since the browser
   gives it none.
4. **It gets nothing else:** no messages of Pyrsos-IM, token, settings, call, frequency, tune or PTT.
   *Added since in 0171: it is told which stations were heard, and where the station is. Added since in 0176: it reads the frequency, and may ask the operator for a call and to save a file.*

### Which app is meant

5. **An app has an identity of 8 bytes,** which its developer chooses at random once, when he makes the app. Every later release keeps it;
   another app gets another one. It goes as a critical parameter, base type 0x10, with the opening of a channel and with its answer, once
   for each channel. A station that has another app with the same number refuses the channel with status 2, before any data of the app has
   passed. The identity prevents a mix-up. It proves nothing about who made the app.
6. **The gateway takes the number and the identity from the installed file,** never from what the app says.
7. **The version is that of the data format,** not of the app's release. It has to be the same on both sides.
8. **The page says what the other station's answer means, and no more.** Status 1: "The other station does not have this app, or it is
   off." Status 2: "The other station has another version of this app, or another app with the same number." Status 3: "The other station has
   no channel free."

### On, off and removed

9. **An app is on, off, or removed.** A new one is off. Opening or closing the browser changes nothing. On: the station accepts its channels.
   Off: its channels close, records under way get the outcome that the transport reports for a closed channel (spec 7.1), and what
   was received stays.
10. **A file never replaces an app silently.** With the same identity it is offered as an update, which keeps the data. If the
    update has another version of the data format, it is refused while records wait that the app has not finished with: the new release might
    not understand them. The operator opens the app first, or discards them. With the same number and another identity a file is refused until
    the first app is removed. *Added since in 0181: an app may name where its newest file is, and the gateway looks there if the operator allows it.*
11. **Removing deletes the app's data.** If there are records that the app has not finished with, the page says how many and asks.

### Records

12. **The gateway answers ACCEPTED once the record is in the app's store on disk,** also when no browser is open. It means that the record is
    kept, not that somebody has seen it. Records do not expire.
13. **A record stays until the app says that it is finished with it.** Handing it to the browser is not enough: if the browser closes or
    fails before that, the app gets the record again when it is opened next. An app has to expect a record twice.
14. **If the store fails or is full, the record is refused as 0x84,** which may be sent again. The page shows for each app how many records
    wait and how much space they take, and can discard them.
15. **A record whose outcome is unknown may have arrived.** An app that lets its user send again has to mark its records, so that the other side
    recognises a repeat. The gateway cannot check this; the example app shows it.
16. **An app sends only to a station with an open session.** It does not call. A channel is opened with the first record and used again
    until the session ends.

### Airtime

17. **An app has 5 minutes of transmission in any 60 minutes.** What counts is the time its records are on the air at this station, repeats
    included. In a burst shared with others it is its part. Acknowledgements of what the other station sends do not count.
    *Changed since in 0177: an operator may approve a transfer, such as a file, for which this does not hold, away from the calling frequencies.*
18. **A record starts only if its time in the mode of the moment, without repeats, fits what is left.** If repeats use up the rest, the record is
    cancelled before the next burst and its outcome is the one the transport reports, usually "delivery unknown"; apps have no outcomes of
    their own. A burst is never cut for this.
19. **The page says why the app waits and when it goes on.** "Allow more" adds 5 minutes to what the app may use in
    the 60 minutes that follow. What it has used stays counted.
20. **The time used is kept in the store and holds over a restart.** If the computer does not know the time after a restart, what was used before
    counts as used just now.
21. **The limits of the station (spec 13.3), Pause and Stop come first.** No allowance passes them. Stop ends the records of
    apps like all others, and none starts again by itself.
22. **Messages of Pyrsos-IM go before records of apps** (spec 7.9), from one burst to the next.
23. **To start with: 4,000 bytes a record and 8 waiting for each app.** Without repeats, 4,000 bytes take about 45 s in mode 1, 2 min 15 s in
    mode 0, and about 9 minutes on a narrow channel, where point 18 therefore refuses them.

The figures of points 17, 19 and 23 are first values, a matter of the gateway and not of the protocol. Field tests decide.

### Numbers

24. **Experimental numbers are not registered.** A developer picks one from 0x8000 to 0xFFFF at random. Spec 15.3 says "first come, first served"
    today; it changes with step 5. *Done, in revision 15.*
25. **A registered number that is withdrawn stays in the registry, marked, and is not given to another app.**

## Step 1, the transport

- `StationRuntime.serve` and `withdraw`: an application is served from now on, or no longer, in the sessions that are open too. Withdrawn, its
  channels close with reason 0 and their records end as spec 7.1 says. A channel asked for or accepted during session setup, for an
  application that is gone when the session is up, closes at once.
- `open_channel` gives the channel that is there, open or being opened, whichever station asked for it, and asks the peer for a new one only if
  there is none. It asks for nothing if this station does not serve the application, the session is not connected or is about to move to another
  frequency, or 8 channels are in use. `close_channel` closes one.
- `on_channel` tells what became of a channel: open, refused with the peer's status or without an answer, closed.
- After a CHANNEL\_OPEN the peer has the floor, as after a POLL (decision 0038), so that nothing else this station sends meets its
  answer.
- After a refusal nothing asks again by itself. The next request takes another number (decision 0026).
- Pyrsos-IM uses none of this and is as before: its channel is asked for with the session.
- A station of release 0.4.0 and one with this step, on the real modem in simulation at 10 dB, steady and fading, each calling the
  other: the older one refuses the new channel with status 1, and records of Pyrsos-IM go on in both directions.

## Step 2, the apps and their data

- **The file** (`gateway/appfile.py`). The block of JSON is a `script` element of type `application/json` with the id `pyrsos-app`. It holds
  `name`, `release`, `author` and `licence`, of at most 60 characters each, `profile` as `"0x9A41"`, `version` from 1 to 255, and `identity`, 16
  hexadecimal digits. Only experimental numbers are taken, since no registered one belongs to an app. An identity that comes with another number
  is refused. *Changed since in 0173: a registered app has a number of its own, and an app may change its number with an update.*
- **The store** keeps the file, the app's settings, at most 32 KiB, the records it is not finished with, at most 1,000 or 2 MB for each app, and
  for the last 1,000 it sent the key, the outcome and a digest, not the data.
- **Sending** (`gateway/apps.py`). A record is kept under a key that the app chooses, before anything is queued (spec 13.2). It waits for its
  channel, and through a recovery of the link or a move to another frequency. It ends as "not sent" if the channel is refused, no channel is
  free, the session ends or the app is turned off before it left. After a restart of the gateway, what waited was not sent, and what was being sent
  is "delivery unknown".
- **The API**, under `/api/v1/apps`: operators add, update, turn on and off and remove apps, and discard records; users read and finish
  records, send new ones and keep the settings. Events are `app.changed`, `app.record` and `app.result`. The request
  that brings a file may have 1 MiB, every other one 64 KiB as before.

## Step 3, the box and the apps on the page

- **The box** (`gateway/appbox.py`). An operator or a user opens an app, and the gateway gives the page an address for its frame that is good
  once, for a minute, since a browser sends no token with a frame. The policy names the hash of each script with the line in front of it that
  removes WebRTC. A script that a browser reads otherwise than the gateway does has another hash and does not run. A script cannot be
  loaded, written into the page or put into an attribute such as `onclick`. A form is not submitted either: an app has a button of its own for
  that.
- **The area Apps** is beside Pyrsos-IM, on a line under the header, for a gateway that has apps. The band, Tune and what the radio says are on the same
  line and stay there in both areas: they are the station's. The header keeps what an operator needs at once: the language is at the foot of the page, and the
  connection to the gateway is named only while there is none. Operators see it always, users once there is an app, viewers
  never. An app that is open stays so while the operator is in Pyrsos-IM. An app that is off can be opened, to read what it has.
- **The bar of an open app** has its name, the stations with a session, and what holds the app up. Pressed, they open a menu: a field for a callsign, and the stations heard, which
  narrow to what is typed. With a session it has QSY too, and the bar tells what became of it. So the operator
  does both without leaving the app. The app itself cannot (point 16). An incoming call is shown in every area.
- **A light** on Pyrsos-IM or on Apps says that something new came there while the operator looked at the other, and on Apps also that an app
  that is not open has new messages.
- **The page warns** when an app has 80 percent of the records or the bytes that the store keeps for it.
- **Messages** (`ui/apps.js`). The app sends `{ask, id, ...}` to its parent window and gets `{answer: id, ...}`, or `{answer: id, error}`:

| The app asks | with | and gets |
| --- | --- | --- |
| `start` | | `callsign`, `stations` with a session, `language` of the page, `settings`, `air_left_s`, and `sent`, the last 100 it sent with `key`, `to`, `state` and `reason` |
| `send` | `to`, `key`, `data` as a `Uint8Array` of 1 to 4,000 bytes | `state` and `reason` |
| `finished` | `record`, its number | |
| `save` | `settings`, a text | |

- After `start` the page tells the app, without being asked, `{tell: "record", id, from, arrived, data}` for each record that it is not
  finished with, `{tell: "result", key, state, reason}`, `{tell: "stations", stations}` and `{tell: "air", left_s}`. Everything before `start` is refused as
  `not_started`.
- **An app cannot keep the gateway busy:** the page answers one question at a time, at most 20 a second, saves settings at most once a second, and
  refuses what an app asks while 50 questions wait.

## Step 4, the airtime

- **What counts** is measured: from the moment the modem gets a burst to the end of its transmission, in the part that the frames of an app have of its
  bytes, repeats and RECORD\_CANCEL included, also when the burst failed or was cut. The opening of a channel does not count, nor does what the
  station answers. `StationRuntime.on_air` tells it between two bursts.
- **What a record needs** is worked out before it starts, from the frames it is cut into, as many to a burst as the modem says fit, in the mode of the
  moment (`record_ms`). What records under way still need is set aside for them. In simulation the two agree to the millisecond on a clear path.
- **A record that does not fit waits,** and those of the same app behind it wait too, in their order, at most 8 as before. One that needs more than the app may
  have at all ends as `not_sent`, reason `airtime`.
- **When the time is used up,** what the app still has in the queue, repeats included, does not go out any more and its records are cancelled (spec 7.6). Such a
  record ends as `delivery_unknown`, as `rejected` if the other station answers the cancellation, or as `not_sent` if nothing of it had left,
  with the reason `airtime`.
- **The store** keeps the time of each burst for 60 minutes (`gateway/airtime.py`). "Allow more" is kept in the same way, as time below zero. After a restart
  without the time of day what was used counts as used just now, and what was allowed is over.
- **Messages of Pyrsos-IM** are in the class interactive (spec 7.9) and records of apps in normal, from one burst to the next.
- Every station with a modem has apps now. Not tried on a radio.

## Step 5, the example app and the guide

`demo/weather-report.html` sends weather reports between two stations, and shows how an app marks what it sends (point 15), keeps what came before
it says that it is finished, and takes the colours of the gateway's page and its language. It is on at both stations of the demo from the
start. An operator who removes it does not get it again.

[`docs/apps.md`](../apps.md) is the guide. Its smallest app is run between two stations in CI, and its limits and error names are checked against the code.

## Left for later

Programs outside the browser, an app that calls by itself, an online list, updates over the internet *(since in 0181)*, several versions of one app at
once. Pyrsos-IM stays as it is.

## Tested so far, outside the repository

These are the browsers that were tried, not a guarantee. The test is a part of CI now, with Chromium and the gateway's own page
(`tests/e2e/test_apps_browser.py`), so that a change of the page or of the browser that opens the box is seen. It also tries WebRTC from a module, from
an attribute and by a class that is left. Until the box has been in use for a while, apps are marked experimental on the page.

A page that tries to get out of the box, against a copy of points 2 to 4. As a check, the same page in a weak box got out in 17 to 19 ways.

| Browser | Closed box |
| --- | --- |
| Chrome 158, Linux, over HTTP and over HTTPS | Nothing got out, WebRTC included |
| The same as a phone, emulated, over HTTP | Nothing got out, WebRTC included |
| WebKitGTK 2.52, the engine of Safari, on Linux | Nothing got out. This build has no WebRTC, so that part is open |
| Firefox 162 on a real Android phone | Nothing got out, WebRTC included |
| Firefox 160, Linux | Nothing got out, WebRTC included |
| Safari on a real iPhone or Mac; Chrome on a real phone | Not tested |

## Limits

- The box is as good as the browser. A fault in a browser can open it.
- An app can annoy inside its frame, and can keep its browser tab busy.
- The gateway cannot tell whether a person pressed Send. The airtime limit holds either way.
- What an app sends is in the clear, as everything in version 1 of the protocol.

## Open

- Whether an app that is served by the gateway may have any licence. This needs a qualified answer before anything is promised in public.
  *Decided since by the maintainer: an app that an operator adds is a file of its own, is not distributed with the gateway, and has the licence its author gives
  it. The weather report, which developers are told to start from, is under the MIT licence.*
