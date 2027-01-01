<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Application profile 0x0104 v1: EmComm Map

Status: registered (decision 0173). Points on a map that several stations keep together. Section numbers refer to the Pyrsos Protocol Specification v1.0.

- **Channel.** Its opening and the answer have one critical parameter, base type `0x10`: the identity `17523664b679a8d9`, 8 bytes. A station whose
  application has another refuses the channel with status 2 (7.1).
- **Record.** One or more points, at most 4,000 bytes of UTF-8 text together, the character U+001E between two points. A point has these parts, separated by the character U+001F:

| Part | Value |
| --- | --- |
| Identity | 8 hexadecimal digits in lower case, chosen at random when the point is marked |
| Station of origin | The callsign of the station that marked it, or empty if it is the one that sends the record |
| Count | 1 when the point is marked, and one more with each change, to 99,999 |
| Time | Of this version, in UTC Unix seconds, by the clock of the station that made it |
| Changed by | The callsign of the station that made this version, or empty if it is the station of origin |
| Exercise | `x` if the point is part of an exercise, else empty |
| Kind | A letter from `a` to `z`, below |
| State | `o` open, `r` resolved, `x` removed |
| Latitude, longitude | Two parts: hundred thousandths of a degree in WGS 84, whole numbers, negative for south and west |
| Radius | Of an area around it, in metres, 1 to 100,000, or empty |
| Name | One line, at most 80 characters, or empty |
| Description | At most 1,000 characters, or empty. It may have line feeds (U+000A) |

Neither text has any other control or format character. The application lets an operator write 40 and 200 characters.

| Kind | | Kind | |
| --- | --- | --- | --- |
| `f` | Fire | `s` | Supplies |
| `m` | Medical incident | `h` | Shelter |
| `d` | Danger | `c` | Command post |
| `w` | Flood | `e` | Meeting point |
| `r` | Road closed | `a` | Radio station |
| `t` | Team | `l` | Landing site |
| `p` | Power supply | `n` | Internet access |
| `u` | Water supply | `y` | Fire hydrant |
| `o` | Other | | |

Example, with `|` for U+001F: `8ea89be1||1|1798770369|||f|o|3803000|2335000|2500|Pateras ridge|Access from the south`, a fire with an area of 2.5 km around it, sent by the station that
marked it.

**Every station may change a point,** and a change is a new version of it: the same identity and station of origin, a count one higher, the time and the callsign of the station that changed
it. A removed point is a version too, so that the others learn of it.

**What a receiver does.** It ignores a point that is not as above, and keeps the others of the record. Of two versions of a point it keeps the one with the higher count; if they are equal, the
later time; if those are equal too, the callsign that comes later in the order of ASCII. So all stations end with the same version, in whatever order and by whichever way the points come. It shows a
kind that it does not know as `o`, and a state that it does not know as `o`. Parts behind the description are from a later release: it keeps them and sends them on.

**Passing on.** A station sends points of others as they are, with the station of origin. It keeps which version each station is known to have: the one it got from it, and the one it sent and that
was accepted. What a station is not known to have is what there is to send to it. So stations that each have a session with one in the middle have the same map after it has sent to each.
Nothing proves who marked or changed a point.

**An accepted record is not an answer.** It says that the other gateway has the points, not that somebody saw them.

**The map itself is never sent.** Each station has its own (decision 0179).

**Implementation:** [`emcomm-map.html`](../../src/pyrsos/gateway/stationapps/emcomm-map.html), AGPL-3.0-or-later. It comes with the gateway (decision 0172).
