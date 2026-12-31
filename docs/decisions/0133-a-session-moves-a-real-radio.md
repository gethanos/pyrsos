<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0133 A session moves a real radio

- Task: T7.12
- Status: accepted
- Wire impact: none

## Context

QSY (spec 12) is built and tested in simulation (decisions 0100 to 0107). The gateway had none: a session on a real
radio stayed on the calling frequency, where it takes the time of every other station. On a real radio the dial
belongs to the operator (decision 0127), who can turn it at any moment, also during a move.

## Decisions

1. **QSY is the operator's setting, off by default:** `modem.qsy = true` in the station file. The station then
   offers it in session setup. It stays off on the air until the review of M8.
   *Changed in 0170: it is on, and `modem.qsy = false` turns it off.* A modem whose timing does not fit the
   bound of decision 0101 has no QSY, and the log says why.
2. **The operator asks for a move,** with up to three dial frequencies (`POST /api/v1/sessions/{id}/move`), in a
   session that his station opened. They are proposed as he named them (decision 0127).
3. **What another station proposes is accepted only inside `modem.qsy_ranges`** (decision 0100). The whole passband
   fits in one range, and the calling frequency in the same one. Without ranges every proposal is refused, and
   the operator's own moves work.
   *Changed in 0170: the operator is asked, and the ranges are gone.*
4. **The station has two frequencies:** the one the operator chose, where it calls and to which it returns, and,
   while a session is away, the session's. Only the first is kept over a restart.
5. **The dial is read before each move and return.** When it is not where Pyrsos had it, or the radio is in another
   mode, the operator has changed it. Pyrsos leaves it so, the move fails, and the station is paused, not inhibited.
   After a failed return the station belongs to its calling frequency again. It goes on as soon as the dial is
   there, or where the operator chooses. A dial that he brought back to the calling frequency himself is a return
   that succeeded. A radio that Pyrsos itself left elsewhere, because it did not take the frequency of a move, is
   brought back.
6. **A move counts when the dial and the mode read back** (decision 0132, point 7). A radio that keeps a mode for
   each band is set to the mode for the modem again. Half a second after that the station sends and listens.
7. **A failed move is told and not repeated** (spec 12.5). The page says what happened and offers the same move
   again, or another frequency. "You are both back" appears only when the session has resumed.
8. **Whatever would disturb a transaction waits or is refused.** A tune waits for its end before it holds the
   station's traffic, a test of the levels is refused with `busy`, and choosing a frequency ends the session, as it
   says before. Pause works at once: the operator wants silence, and the transaction then fails by its own timers.

## Tests

On emulated radios and virtual sound cards, in real time: two gateways move to another frequency, exchange a message
there and return when the session closes; and with one radio that does not take the frequency, both are back on the
calling frequency and the session goes on. The dial turned by hand before a move, before a return and back to the
calling frequency is tested with Hamlib's `rigctld` on an emulated radio.

## Limits

- Nothing here was shown on a real radio. The half second is provisional until it is.
- The virtual cards carry sound whatever the dials say. The tests drop the frames that arrive while the two dials
  differ, but a signal in part on another frequency is not shown.
- A choice of 30 m keeps the modem to its robust mode, and a session's move does not change that. A move from
  another band to 30 m does not set it. A station refuses such a proposal, since both frequencies have to be in one
  range.
  *Changed in 0170: a session that moves to 30 m has the narrow signal there.*
- A gateway that stops while a session is away leaves the dial there. When it starts again it is paused until the dial
  is on the calling frequency or the operator chooses.
