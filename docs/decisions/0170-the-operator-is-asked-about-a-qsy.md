<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0170 The operator is asked about a QSY

- Task: T7.12
- Status: accepted
- Wire impact: none

## Context

Two stations in a session can move to another frequency (spec 12). In the gateway this was off until both operators turned it on
in their station files (0133), and a station went along only inside frequency ranges that its operator had written there (0100).
Hardly any station has it so, and the calling frequency stays busy. In the scenarios with twelve stations 78 percent of the
records were accepted without QSY, and 96 percent with it.

An operator is responsible for his radio and may work on any frequency (0127). Whether his antenna serves another band is
something he knows and Pyrsos does not.

## Decisions

1. **Every station on a radio has QSY.** `modem.qsy = false` in the station file turns it off. `modem.qsy_ranges` no longer has an effect,
   and a file that has it still works.
2. **The operator is asked.** The page of the station that is asked shows, in every area, "SV1ABC asks for QSY to 7116.0 kHz", with *Go* and *Stay*. He
   may go to any frequency: there are no band limits.
3. **A switch lets the station go along by itself,** *Go along with a QSY inside the band*. It is off until he turns it on, and holds over a
   restart. By itself the station goes only inside the band it is on, with the whole signal. A QSY to another band is always
   his decision.
   *Moved since in 0171: the switch is in Status, Settings, Station.*
   The bands are taken as wide as they are anywhere (`gateway/moves.py`), since they only say when he is asked.
4. **Without an answer both stay where they are.** The initiator proposes up to four times, 15 s apart, so he has about a minute. *Stay* is
   sent as reason 4 of QSY\_REJECT.
5. **While he is asked, nothing is agreed.** The session's records wait and spend no retries, and a tune does not wait. His answer goes out while the
   initiator listens for it, which on Pyrsos-DATAC is the first 8 s after its proposal. Given later, it goes out after the next one. If no
   further one comes for 30 s, or another frame of the initiator does, the initiator has given up: nothing is sent, and
   the page says so. The states are written in `state/qsy.py`.
6. **An operator who ends the session** while he is asked does not go along.
7. **On 30 m the signal is narrow** (0137), also for a session that moves there.
8. **The page says when a QSY helps:** a third station heard in the last ten minutes on the calling frequency is named in the session, for the
   operator who can ask. It proposes no frequency, since nothing has listened there.
9. **After a QSY to another band the page reminds the operator of Tune,** where Pyrsos can start the tuner. None is keyed by itself.

A station of version 0.4.0 that has QSY on works with this one in both directions. One that has it off does not offer it, and
the page then shows no QSY button.

## Tests

- Each row of the lifecycle of the station that is asked, in `tests/unit/state/test_qsy.py`.
- Two stations in simulation and the gateway of the one that is asked: he goes, stays, does not answer, answers after 2 to 50 s
  and too late, ends the session, and lets the station go by itself.
- Two gateways on emulated radios and virtual sound cards, in real time: inside the band without a question, and from 20 m to
  30 m with one.
- The page in a browser: the question, both answers, the switch, and what the page says.

## Limits

- No QSY between two real radios has been tried.
- Only the station that opened the session can ask (spec 12.2).
- During the move no tuning carrier is keyed, so a radio whose antenna does not fit the new band sends its first bursts there into
  that antenna. The operator who presses *Go* decides about that. Inside a wide band, such as 80 m or 10 m, it can happen by
  itself too, where he has turned the switch on.
- A station whose operator is away and has the switch off answers nothing for about a minute, and the session waits.
