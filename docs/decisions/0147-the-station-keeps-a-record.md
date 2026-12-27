<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0147 The station keeps a record

- Task: before the first contacts between real stations
- Status: accepted
- Wire impact: none

## Context

The gateway's log says what the radio and the operator did. It did not say what was received, how strong, which frames went out or
what became of a message, and it went to the terminal unless the station file named a file for it. Nobody could have told
afterwards why a contact failed.

## Decisions

1. **Every station keeps a record,** `gateway.record.jsonl` beside its store: JSON Lines with the UTC time and a kind. `sent` has the
   frames of a burst given to the modem, `heard` a received frame with its mode and signal-to-noise ratio, both with the frame's
   name and size; `event` is the event stream's, `log` a line of the log, `start` names the version and the system.
2. **The text of messages is never in it,** nobody's: the record is there to be given to others. Of a RECORD\_SINGLE, a
   RECORD\_FRAGMENT and a DATAGRAM it has the channel, the record's number and the part, and no byte of the content; of a frame that
   is not valid only the reason. Of every other frame it has the bytes.
3. **It is on by default** and holds at most 25 MB; the oldest part goes. `record = false` under `[log]` turns it off.
4. **It never disturbs the station.** A record that cannot be opened or written is said once in the log and given up.
5. **One command packs it for sending,** `python -m pyrsos.gateway.report STATION_FILE`: the record, the log, the station file, the
   versions and the settings kept in the store. It has no token, no key and not the store. Nothing is ever sent by itself.

## Limits

- The callsigns heard are in it, and what a beacon says, such as a locator. They are on the air for everyone.
- A burst that the modem sensed and could not decode is only counted, in the modem's own figures.
- `sent` is the time the modem got the burst. The line of the log after it says how long the radio transmitted.
- The times are the computer's clock, so two records agree as well as the two clocks.
