<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0100 QSY candidates a station can reach without a tuning carrier

- Task: T6.3
- Status: accepted
- Wire impact: none

## Context

A QSY moves a session to a candidate frequency (spec 12). The station's antenna may not be matched
there, and a tuning carrier, which would match it, is never keyed while a session exchanges
frames or during a rendezvous (spec 12.3, 13.3). Spec 16.1 leaves open how a station treats a
candidate it cannot reach without one. Tuning on the candidate before the move, or after it
before the rendezvous, is forbidden; assuming every candidate is reachable could key a
transmitter into an antenna that is not matched. Pyrsos cannot measure the antenna system, so
only the operator can say where the station transmits acceptably without a tuning carrier.

## Decisions

1. **The operator declares the ranges.** The station file lists the frequency ranges, in Hz,
   where the station may transmit without first keying a tuning carrier. The declaration is the
   operator's assertion about the station; Pyrsos does not measure or guarantee it, and a
   radio's support for a frequency or the simulator's channel are never taken as evidence of it.
2. **A candidate is reachable when its whole occupied passband lies in one declared range.** The
   passband is the candidate's dial plus the occupied bandwidth that the session's link profile
   declares relative to the dial (spec 11, 12.1), taking the widest of the profile's modes, since
   the mode can change after the move. A range includes both its ends, and so does the passband:
   a passband from L to H Hz is inside a range from A to B Hz when A <= L and H <= B.
3. **No declaration means no QSY for that station.** Empty, the default, means nothing is
   reachable: the station proposes no QSY and rejects every proposal with reason 3 (local radio
   limitation). An existing station file therefore gains no QSY by this change. This makes QSY
   opt-in per station; it says nothing about whether QSY suits a given radio.
   *Changed in 0170: the ranges are gone. By itself a station stays on its band; the operator decides about the rest.*
4. **Each station applies its own declaration, to both sides of a transaction.** The initiator
   proposes only candidates reachable for itself. The responder checks every received candidate
   against its own declaration and never takes the initiator's proposal as evidence of its own
   reachability.
5. **The responder's choice is deterministic.** Reachability joins the responder's other checks of
   a candidate (spec 12.1 and 12.2: band plan, permission, occupancy). It selects the first
   candidate, in the initiator's order, that passes all of them. When no candidate is reachable,
   it rejects with reason 3; how the other reasons are chosen when candidates fail other checks
   is settled with the state machines (T6.4).
6. **No change on the wire.** Reason 3 exists (spec 12.2). The configuration, the reachability
   check and the choice are built and tested in T6.4; simulated stations declare their ranges in
   the scenarios, so both reachable and unreachable candidates are exercised.
7. **Tuner memory stays out.** Some radios restore a remembered tuner setting when the frequency
   changes, without a carrier. Whether that is safe is hardware-specific and has not been
   measured on any radio; if hardware results support it, it can only inform what an operator
   declares, never widen the ranges on its own.
8. **The specification.** Spec 16.1 lists this as open. Its row is updated when the
   specification next opens a revision, with the other QSY results of M6.
9. **Decision 0099 point 4** says an arrival that does not exist for its receiver gives no busy
   indication. That holds for reception only: no record and no reception event. Carrier sense
   follows 0099 point 5, so a station that was on the frequency when an arrival began senses it
   until it retunes. The note carries a correction marker.

*Changed in 0127: a candidate that the operator names for the own station needs no declared range (points 3 and 4).*
