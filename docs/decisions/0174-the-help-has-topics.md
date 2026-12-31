<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0174 The help has topics

- Task: T7.29 (follows 0062)
- Status: accepted
- Wire impact: none

## Context

The help was one long panel. It said nothing about apps, the station's locator, newer versions, the station's record or the end of Pyrsos, and one paragraph
about other devices.

## Decisions

1. **The help is a menu of topics, one shown at a time:** Start here, Stations and calls, Being seen, Messages, Apps, Band and tuning, Transmitting safely, Other
   devices, This gateway. The menu is beside the text. On a narrow screen the menu comes first, and each topic has the way back to it.
2. **It opens where the operator is:** at Apps in that area, at Messages in an open conversation, and otherwise at the start.
3. **What concerns a radio is shown only by a gateway that has one,** as before.
4. **A name in italics is a name on the page.** A test takes every such name of the help, in each language, and fails when no button, switch, list or state outside
   the help has it. What is outside the page, such as an entry of the start menu, is in bold.
5. **The promises stay tested** against two running gateways (0062, point 7).
