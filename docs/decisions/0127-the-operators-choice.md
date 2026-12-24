<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0127 The operator's choice

- Task: with T7.8
- Status: accepted
- Wire impact: none

## Decisions

1. **The operator is responsible for how the station is used.** What the radio supports and the operator
   asks for, the protocol does not refuse. Pyrsos provides the means to communicate.
2. **The operator chooses the frequency** and may change it at any time. A band may have a default calling frequency as
   a meeting point. It restricts nobody. No band plan is compared with the operator's choice, for traffic or for a tune:
   bands differ between countries and change. A channel profile (spec 5.8) is a set of settings and restricts nobody.
3. **What nobody at the station asked for stays careful.** Pyrsos's own defaults lie inside the bands. A
   candidate of a QSY that another station proposes is accepted only inside the ranges the station's operator
   stated (decision 0100). A candidate that the operator names is proposed as it was named, and the other station checks
   it for itself.
4. **Nothing is transmitted where the operator neither chose nor allowed it.** The dial is read before keying,
   as before.
5. **A tune does not end a session.** It waits for the burst under way or for the end of a QSY transaction, the
   session's frames wait for it, and the session goes on.
6. **The transport defines no encryption and restricts no application's data.** It carries what it is given. What an
   application sends is the responsibility of its developer and of the operator. Pyrsos-IM sends plain text.
7. **The protection against faults stays:** PTT that does not release, a radio that does not answer, a burst that ends
   early. Limits that protect the hardware have a default and a setting.

8. **Software that is not tested on the air says so and leaves the choice to the operator.** Until
   field testing is complete its use there is for testing, and no message should depend on it. The documents forbid
   nothing.

## What follows

This note and the specification state the rules. The code follows: the frequency and the tune in the gateway with
T7.8, the tune during a session after it, and the operator's own candidates in a QSY after that. Until then
the gateway compares a tune with `tuner.bands` and refuses it during a session (decision 0090), and a station
proposes only candidates inside its own ranges (decision 0101 point 8).

Unchanged: QSY is used on the air only after the review of M8.
