<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Application profile 0x0100 v1: Weather report

Status: registered (decision 0173). Two stations exchange weather reports, typed by the operators. Section numbers refer to the Pyrsos Protocol
Specification v1.0.

- **Channel.** Its opening and the answer have one critical parameter, base type `0x10`: the identity `2e60514053d6cf6b`, 8 bytes. A station whose
  application has another refuses the channel with status 2 (7.1).
- **Record.** One report for each record, in either direction: a JSON object in UTF-8.

| Member | Value |
| --- | --- |
| `mark` | A short text, chosen at random for each report. A report with a mark that this station has given before is the same report |
| `temperature` | Number, °C. Required |
| `pressure` | Number, hPa, or `null` |
| `wind` | Number, km/h, or `null` |
| `remark` | Text of at most 100 characters, which may be empty. A receiver shortens a longer one |

A receiver ignores a record without a valid `mark` and `temperature`, takes any other member that is not as above as missing, and ignores members it does not
know. It accepts the record in each case. It shows the station that sent the record and the time when it arrived; neither is in the report.

Example:

```json
{"mark":"9f1c2ab04d7e","temperature":21.5,"pressure":1013,"wind":null,"remark":"Clear sky"}
```

**Where.** Not on a calling frequency: the implementation does not let its operator send there, if the gateway knows the frequency.

**Implementation:** [`weather-report.html`](../../src/pyrsos/demo/weather-report.html), MIT licence.
