<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Write an app for the Pyrsos gateway

An app is one HTML file. An operator adds it to his gateway, and it exchanges data with the same app at another station, over HF. You write no radio
code: the gateway finds the station, sends the data, repeats what was lost and keeps what arrives.

What this page describes may still change.

## See one work

You need no radio. Start the demo ([README](../README.md)), open the page of each of its two stations, and choose *Apps*, *Weather report*, *Open*. Connect
from the bar above the app and send a report. The app is one file, [`weather-report.html`](../src/pyrsos/demo/weather-report.html): copy it and change it. More apps to try
are in the folder [`apps`](../apps/README.md).

## The smallest app

```html
<!doctype html>
<meta charset="utf-8">
<title>Hello</title>
<script type="application/json" id="pyrsos-app">
{
  "name": "Hello",
  "release": "0.1",
  "author": "YOURCALL",
  "licence": "MIT",
  "profile": "0x9A41",
  "version": 1,
  "identity": "0123456789abcdef"
}
</script>
<button id="hello" type="button">Say hello</button>
<ul id="heard"></ul>
<script>
let number = 0, stations = [];
const waiting = new Map();

// Asks the gateway's page for something; the answer comes as a message.
function ask(what, more) {
  return new Promise((resolve) => {
    waiting.set(++number, resolve);
    parent.postMessage({ ask: what, id: number, ...more }, "*");
  });
}

addEventListener("message", async (event) => {
  if (event.source !== parent) return;
  const m = event.data;
  if (m.answer !== undefined) {
    waiting.get(m.answer)?.(m);
    waiting.delete(m.answer);
  } else if (m.tell === "stations") {
    stations = m.stations;
  } else if (m.tell === "record") {
    const line = document.createElement("li");
    line.textContent = m.from + ": " + new TextDecoder().decode(m.data);
    document.getElementById("heard").append(line);
    await ask("finished", { record: m.id });
  }
});

document.getElementById("hello").addEventListener("click", async () => {
  const data = new TextEncoder().encode("Hello over HF");
  for (const to of stations) await ask("send", { to, key: to + "-" + Date.now(), data });
});

ask("start").then((s) => { stations = s.stations; });
</script>
```

Choose your own `profile` and `identity` before you give it to anybody (see below). Then try it in the demo: *Apps*, *Add an app from a file*, at both
stations, and turn it on at both.

An app need not send. [`station-map.html`](../src/pyrsos/gateway/stationapps/station-map.html), which comes with the gateway, shows on a map who was heard.

## The block that names the app

It is a `script` element of type `application/json` with the id `pyrsos-app`.

| Field | |
| --- | --- |
| `name`, `release`, `author`, `licence` | Shown to the operator, at most 60 characters each |
| `profile` | The app's number on the air. Pick one at random from `"0x8000"` to `"0xFFFF"`, which is experimental. A registered number is for the app it was given to ([below](#a-registered-number)) |
| `version` | Of the format of your data, 1 to 255. Raise it when an older release would not understand what a new one sends |
| `identity` | 8 bytes, 16 hexadecimal digits, chosen at random **once**. Every later release keeps it |
| `update` | Optional: the https address where the newest file of the app always is, such as `"https://example.org/hello.html"` ([below](#give-it-to-others)) |

Two apps that happen to have the same number are told apart by the identity. The version has to be the same at both stations, the release need
not. This gives you an identity:

```sh
python3 -c "import secrets; print(secrets.token_hex(8))"
```

## What an app asks

The app sends `{ask, id, ...}` to `parent`, and gets `{answer: id, ...}`, or `{answer: id, error}`. `start` comes first.

| `ask` | With | Answer |
| --- | --- | --- |
| `start` | | `callsign` of this station; `locator`, its place as a Maidenhead locator, or `null`; `stations` with a session; `heard`, the stations heard; `language` of the page, such as `"en"`; `settings`, what you saved; `air_left_s`; `frequency_hz`, as in `radio` below; `map`, the maps with roads that this gateway has: `zoom`, their closest level, `areas`, for each map its west, south, east and north in degrees, and `text`, whose data it is, which you show beside it; or `null`; `sent`, the last 100 records you sent, each with `key`, `to`, `state`, `reason` |
| `send` | `to`, a callsign; `key`, your own name for this record; `data`, a `Uint8Array` of 1 to 4,000 bytes | `state`, `reason` |
| `finished` | `record`, the `id` of a record that came | |
| `save` | `settings`, a text of at most 32 KiB | |
| `estimate` | `to`, a station with a session; `bytes`, how much; for more than 4,000 also `piece`, the size of each record | `seconds` on the air in the mode of the moment, without repeats; `fits`, whether it could go now, in the time the app has left; `calling`, whether the station is on a calling frequency, or `null` if the gateway does not know |
| `get_map` | `locator`, of 4 or 6 characters in capitals, for a map of another place than the station's; it may be left out. The page opens *Status*, *Settings*, *Maps*, where the operator gets such a map. Ask it only when he has pressed a button for it | Nothing, or `not_operator` |
| `tile` | `z`, `x`, `y`: a part of that map, in the usual numbering of map tiles | `data`, a `Uint8Array` with a vector tile as OpenStreetMap is served by Protomaps, not packed; or `null` where the map has none. [EmComm Map](../src/pyrsos/gateway/stationapps/emcomm-map.html) shows how to draw one |
| `cancel` | `key` of a record you sent | `state` and `reason`. One that waits ends at once. For one that is under way a `result` follows: it may have arrived |
| `keep` | `name`, 1 to 100 letters, digits, `.`, `_` or `-`, the first a letter or a digit; `data`, a `Uint8Array` of at most 48,000 bytes | |
| `item` | `name` | `data`, or `null` if you keep nothing under this name |
| `items` | | `items`: for each, `name` and `bytes` |
| `forget` | `name` | |
| `file` | `name` of the file, `data`, a `Uint8Array` of at most 2,000,000 bytes | The operator is asked. Once he agrees, the browser saves the file |
| `transfer` | `to`, `bytes` and `piece` as for `estimate`, at most 250,000 bytes | `seconds`. The operator is asked. Once he agrees, what you send to this station goes in [the time of the transfer](#a-transfer) |
| `end_transfer` | | |
| `connect` | `to`, a callsign | The operator is asked. Once he agrees, the station calls; `stations` tells you when there is a session |

What you `keep` stays in the gateway, for every browser that opens the app, also after an update of the app: at most 1,000 items and 2,000,000 bytes together.

`file`, `transfer` and `connect` are answered when the operator has pressed a button, in the line above your app. Meanwhile you can go on asking other things. To take a
file **from** the computer you need nothing from the gateway: `<input type="file">` works in an app.

`estimate`, `cancel`, `keep`, `item`, `items`, `forget`, `file`, `transfer`, `end_transfer`, `connect`, `tile` and `get_map` came with release 0.6.0. The page of 0.5.0 answers `not_understood` to them.
The `locator` of `get_map` and the `areas` of `map` are newer than release 0.6.0. Its page opens the place without the locator, and its `map` has no `areas`.

## What an app is told

| `tell` | With |
| --- | --- |
| `record` | `id`; `from`, a callsign; `arrived`, in UTC seconds, or `null`; `data`, a `Uint8Array` |
| `result` | `key`, `state` and `reason` of a record you sent |
| `progress` | `key` of a record that is sent in several parts; `held`, how many of its `parts` the other station has |
| `stations` | `stations` with a session now |
| `heard` | `heard`: for each station heard lately, the last first, `callsign`; `locator`, if its beacon said one, or `null`; `recent`, whether it is still counted as there; `heard_at`, in UTC seconds, or `null`; `snr_db`, how well it was heard lately, or `null` |
| `map` | `map`, as in `start`: a map has come, gone or changed. What you have of the old ones is no longer true |
| `radio` | `frequency_hz`, the dial frequency that the station works on, or `null`. It is told and cannot be changed |
| `air` | `left_s`, the seconds of transmission the app has left |

The states of a record you sent:

| State | |
| --- | --- |
| `queued` | It waits: for the channel, for time on the air, or for a link that is being recovered |
| `sending` | It is under way |
| `accepted` | The other gateway has it on its disk. Whether somebody has seen it is not known |
| `not_sent` | It did not leave |
| `rejected` | The other station refused it |
| `delivery_unknown` | It may have arrived, or not |

## Five rules

1. **Keep a record, then finish with it.** A record that you have not said `finished` for comes again when the app is opened next. So save
   what you need from it first (`save`), and only then ask `finished`.
2. **Expect a record twice.** Put a mark of your own into each record, and ignore one you already have. If your user sends again what is
   `delivery_unknown`, give it the same mark and a new `key`. The same `key` with the same data is the same record and is not sent twice.
3. **Do not trust what comes.** It was sent by a radio station you do not know. Check it like any input, and show it with `textContent`, never with
   `innerHTML`.
4. **Be short.** HF is slow: 1,000 bytes take about half a minute in the mode a session starts with. Send what is needed. Between two stations that
   can, the gateway packs a record by itself (raw DEFLATE), which saves most with text.
5. **Keep off the calling frequencies.** They are where stations find each other. An app is used on another frequency, after a QSY, unless what it sends is short and cannot wait,
   such as emergency traffic. On one the gateway sends nothing for an app (`calling_frequency`), except for the few that it has in a list for this reason. `estimate` tells you with
   `calling` whether the station is on one: then say that the operator should press QSY. If it
   is `null`, the gateway does not know the frequency, as in the demo: remind him. The [weather report](../src/pyrsos/demo/weather-report.html) shows how.

## Time on the air

Each app may transmit for 5 minutes in any 60, repeats included. A record that does not fit waits, and the page says until when. The operator can allow
5 minutes more. A record that needs more than an app may have at all ends as `not_sent`, with the reason `airtime`. Messages of
Pyrsos-IM always go first.

### A transfer

For more at once, such as a file, ask for a `transfer`. The operator sees the time and agrees, or not. Its records do not count for the 5 minutes. They get
the time that was shown, half as much again for repeats and at least a minute more. After 5 minutes of transmitting the radio rests for 1, unless the operator chose otherwise.

A transfer is refused on a calling frequency (`calling_frequency`): the operator presses QSY first. `estimate` tells you beforehand. It ends with the session, and when the station is on
a calling frequency again. [File Transfer](../src/pyrsos/gateway/stationapps/files.html), which comes with the gateway, shows how to cut a file into pieces and go on after an interruption.

## What an app cannot do

An app runs in a closed frame. It has no internet, no cookies, no storage of the browser and no address of its own, and it reaches nothing of the gateway but
the messages above.

- Everything is in the one file: scripts, styles and pictures (as `data:` addresses), at most 1 MB.
- No script is loaded from elsewhere, written into the page later, or put into an attribute such as `onclick`. Use `addEventListener`.
- A form is not submitted. Use a button of type `button`.
- An app does not choose a frequency or key the radio, and it does not call a station by itself. The operator connects, in the bar above the app or when
  the app asks him (`connect`).
- It sends only to a station with an open session, and never to everybody.
- While it is closed, the gateway keeps what comes for it. It runs only while it is open.

## Errors

| `error` | |
| --- | --- |
| `not_started` | Ask `start` first |
| `not_understood` | The question, or what came with it |
| `no_session` | There is no session with this station now |
| `app_off` | The operator has turned the app off |
| `record_size` | `data` is empty or longer than 4,000 bytes |
| `too_many_waiting` | 8 records of the app are not over yet |
| `key_used` | This `key` was used for other data |
| `too_large` | The settings are longer than 32 KiB, an item than 48,000 bytes, or a file than 2,000,000 bytes |
| `no_room` | There is no room for the item: `forget` others first |
| `no_such_record` | No record was sent with this `key`, or it was long ago |
| `declined` | The operator said no. The same question is not put to him again for 30 seconds |
| `question_open` | He has not answered another question yet |
| `not_operator` | Whoever has the page open may not call a station or approve a transfer |
| `calling_frequency` | The station is on a calling frequency, where apps send nothing |
| `too_many` | 50 questions wait for an answer |
| `too_fast`, `no_answer`, `refused` | Try again later |

A record that ends without having arrived has a `reason`:

| `reason` | |
| --- | --- |
| `status_1` | The other station does not have the app, or it is off |
| `status_2` | It has another version of your data, or another app with your number |
| `status_3`, `no_channel_free` | No channel is free there, or here |
| `no_answer` | The other station did not answer about the app |
| `session_ended` | The session ended before the record left |
| `record_size` | The other station takes only shorter records |
| `airtime` | The app has used its time |
| `cancelled` | You withdrew it with `cancel` |
| `calling_frequency` | The station went to a calling frequency before the record left |
| `transfer_over` | The transfer it was sent in was over before it left |

## What fits, and what does not yet

An app suits two operators who exchange small pieces of data: reports, forms, confirmations of contacts, positions, moves of a game, files of some kilobytes. What
arrives is kept while the app is closed. These are not possible today:

- **Working by itself.** An app runs only while it is open, and only the operator calls a station. A mailbox that answers alone, or a relay, cannot be an app.
- **Sending to everyone.** A record goes to one station, with a session.
- **Reaching a device or the internet,** such as a sensor or a web service.

## Fit in

The gateway's page is dark or light, as the user's device is: `prefers-color-scheme` tells you. `language` tells you which language the page is in, such
as `"el"` or `"es"`. Show your app in it, and in English what you have no text for. The gateway translates nothing of an app; what it asks the operator for your app, it asks in
the language of the page. The example has the colours, and its texts in all of them.

## Give it to others

Give the file to whoever wants it: there is no store, and the operator decides what he adds to his gateway. Amateur radio traffic is
in the clear, so say in the app what it sends. A new release of the app has the same `identity`; the gateway then offers it as an update and keeps the data.

With `update` in the block the gateway can look for the new release itself. It asks the operator first, for each app, and then looks there once a day. Put every release at the same address, with
a new `release`: any file that is not the one he has is offered to him, with both releases, and he decides. The address is https, on a host with a name, without a port. If a release names another
address, the operator is asked again. Gateways of release 0.6.0 and older ignore `update`.

Show what you built in [Show and tell](https://github.com/gethanos/pyrsos/discussions/categories/show-and-tell), if you like: what the app does, where to get it,
and its number and identity, so that others see which numbers are in use. An app works without it, and nobody approves it.

The gateway is under the AGPL. Your app is your own work and has the licence you give it. The weather report is under the MIT licence: an app made from it
keeps the notice at its top.

### A registered number

An experimental number is anybody's, so two apps may have the same. An app that is ready for others may get a registered one, from `0x0100` to `0x7FFF`, which no other app
can use. It needs a published definition of everything it sends, such that somebody else could write it again, and an implementation under an OSI-approved
licence, and it keeps off the calling frequencies (rule 5). To ask for one, open an issue in the repository. The definitions of [Four in a row](profiles/four-in-a-row.md),
[EmComm Forms](profiles/forms.md), [EmComm Map](profiles/emcomm-map.md), [File Transfer](profiles/files.md) and the [weather report](profiles/weather-report.md) show how one looks.

The app keeps its `identity` and is offered as an update. Gateways take the number from the release of Pyrsos that has it in its list, so go on with the
experimental one until then. See [decision 0173](decisions/0173-registered-apps.md).

### Apps that come with the gateway

A few apps come with the gateway. The maintainer chooses them. Such an app is readable source under an OSI-approved licence that is
compatible with AGPL-3.0-or-later, which is preferred and not required; the licences of the app and of the libraries in it are checked each time. It keeps its
notices. If it sends data, it needs a registered number. To propose yours, open an issue in the
repository. See [decision 0172](decisions/0172-apps-that-come-with-the-gateway.md).

For what is behind this, see [decision 0168](decisions/0168-apps-on-the-gateways-page.md).
