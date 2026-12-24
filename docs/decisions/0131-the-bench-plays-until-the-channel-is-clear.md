<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0131 The bench plays until the channel is clear

- Task: T7.7
- Status: accepted
- Wire impact: none

## Decision

A station of the tests on a real modem hears the channel until 2.5 s after the last burst (0117 point 3), **and
after that for as long as its modem finds the channel busy.**

## Why

Noise alone can count as a signal for a moment, less than once an hour. Its end is noticed only in more sound. When
such a moment was the last thing a station heard, nothing more came, and its modem reported a busy channel until the
next burst of anybody. In a nightly run (Q04 on Pyrsos-DATAC, seed 2) that lasted ten minutes. The station could not
probe, lost its link and closed the session, while its peer stayed connected.

A sound card delivers sound all the time, so this cannot happen on a radio. There such a false alarm ends after
about half a second.
