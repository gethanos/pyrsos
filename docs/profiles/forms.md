<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Application profile 0x0102 v1: Forms

Status: registered (decision 0173). Forms that two stations send to each other. Section numbers refer to the Pyrsos Protocol Specification v1.0.

- **Channel.** Its opening and the answer have one critical parameter, base type `0x10`: the identity `a0cdd1799bc83bd0`, 8 bytes. A station whose
  application has another refuses the channel with status 2 (7.1).
- **Record.** One form, at most 4,000 bytes of UTF-8 text, its parts separated by the character U+001F:

| Part | Value |
| --- | --- |
| Number of the form | 8 hexadecimal digits in lower case, chosen at random when it is filled in |
| Code | Which form it is: a letter from `A` to `Z`, and perhaps a second one or a digit |
| Values | What was filled in, one part for each field, in the order of the form. An empty field is an empty part |

A value is text and may have line feeds (U+000A), and no other control or format character. In a field with a choice it is the letter of the choice.

| Code | Form | Fields |
| --- | --- | --- |
| `M` | Message | Precedence, addressed to, signed by, subject, text |
| `C` | Check-in | Name, place, operators, power from, remarks |
| `S` | Situation report | Place, observed at (UTC), situation, people who need help, electricity, water, roads, needed |
| `R` | Request | Precedence, what is needed, how much, deliver to, needed by, contact, remarks |

| Choice | Letters |
| --- | --- |
| Precedence | `r` routine, `p` priority, `e` emergency, `x` exercise |
| Power from | empty: not said, `m` mains, `b` battery, `g` generator, `s` sun |
| Electricity, water, roads | `u` not known, `y` working, `p` partly, `n` not working |

Example, with `|` for U+001F: `5be1070a|C|Maria|Village school|2|b|`, a check-in without remarks.

**What a receiver does.** It ignores a record that is not a form as above, and one with the number of a form that it has from the same station, since a form may come
twice. It shows a letter that is no choice as it came, and the values of a form or a field that it does not know without a name. So a later release can have more
forms, and more fields at the end of a form, with the same version.

**Implementation:** [`forms.html`](../../apps/forms.html), AGPL-3.0-or-later.
