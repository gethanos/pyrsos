<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Application profile 0x0102 v1: EmComm Forms

Status: registered (decision 0173). Forms that two stations send to each other. Section numbers refer to the Pyrsos Protocol Specification v1.0.

- **Channel.** Its opening and the answer have one critical parameter, base type `0x10`: the identity `a0cdd1799bc83bd0`, 8 bytes. A station whose
  application has another refuses the channel with status 2 (7.1).
- **Record.** One form, at most 4,000 bytes of UTF-8 text, its parts separated by the character U+001F:

| Part | Value |
| --- | --- |
| Identity | 8 hexadecimal digits in lower case, chosen at random when the form is filled in |
| Code | Which form it is: a letter from `A` to `Z`, and perhaps a second one or a digit |
| Exercise | `x` if the form is part of an exercise, else empty |
| Station of origin | The callsign of the station that filled it in, or empty if it is the one that sends the record |
| Number | The station of origin counts its forms from 1, 1 to 9 digits. It gives no number again, also when a form was deleted |
| Time | When it was filled in, in UTC Unix seconds, by the clock of the station of origin |
| About | Another form that this one is about: its identity, a colon and its station of origin, such as `5be1070a:SV1TEU`; or empty |
| Values | What was filled in, one part for each field, in the order of the form. An empty field is an empty part |

A value is text and may have line feeds (U+000A), and no other control or format character. In a field with a choice it is the letter of the choice.

| Code | Form | Fields |
| --- | --- | --- |
| `M` | Message | Precedence, addressed to, signed by, place, subject, text |
| `C` | Check-in | Name, place, operators, power from, can offer, remarks |
| `S` | Situation report | Place, observed at (UTC), situation, people who need help, electricity, water, roads, needed |
| `R` | Request | Precedence, what is needed, how much, deliver to, needed by, contact, remarks |
| `A` | Answer to the form it is about | Status, text |

| Choice | Letters |
| --- | --- |
| Precedence | `e` emergency, a life is in danger; `p` priority, urgent; `w` welfare, how somebody is; `r` routine |
| Power from | empty: not said, `m` mains, `b` battery, `g` generator, `s` solar |
| Electricity, water | `u` not known, `y` working, `p` partly, `n` not working |
| Roads | `u` not known, `o` open, `r` with difficulty, `c` closed |
| Status | `s` seen, `a` agreed, `u` under way, `d` done, `n` not possible, `x` withdrawn |

Example, with `|` for U+001F: `5be1070a|C|x||12|1798799400||Maria|Village school|2|b||`, a check-in of an exercise, without an offer and without remarks.

**What a receiver does.** It ignores a record that is not a form as above, and one whose identity and station of origin are those of a form that it has: a form may come
twice, or by another station too. It shows which forms belong to an exercise. It shows a letter that is no choice as it came, and the values of a form or a field that it does
not know without a name. So a later release can have more forms, and more fields at the end of a form, with the same version.

**Passing on.** A station that sends a form of another one leaves everything in it as it is and names the station of origin. Nothing proves who that was: the
receiver shows the station that passed it on as well.

**An answer goes to the station that sent the form.** If that station only passed the form on, nothing sends the answer further by itself: its operator passes the answer on, as any
form, and the station of origin finds the form that it is about.

**An accepted record is not an answer.** It says that the other gateway has the form. That somebody saw it, agrees or has done something is said by an answer.

**Implementation:** [`forms.html`](../../src/pyrsos/gateway/stationapps/forms.html), AGPL-3.0-or-later. It comes with the gateway (decision 0172).
