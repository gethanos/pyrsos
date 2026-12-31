<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0130 A tune during a session, Pause and Send anyway

- Task: T7.8, after the modem on sound cards (decision 0119)
- Status: accepted
- Wire impact: none

## Context

Changing the antenna or tuning it during a session is normal operation (decision 0127). A busy detector hears
energy and knows nothing of what it is. It can be wrong for as long as a carrier or a noise lasts, and the operator, who
listens, can tell.

## Decisions

1. **Holds.** The transmit controller has holds, each with a name. While there is one, it refuses whatever
   the station sends by itself, as `held`. It looks again before the radio is keyed. A transmission already being
   keyed runs to its own end. A hold is no fault and no inhibit: nothing has to be recovered, and frames that wait
   keep their place. A tune is the operator's own act and passes.
2. **A tune holds the station's traffic from the request to its end.** It is asked for at any time, also during
   a session, and no longer refused with `session_active`. It waits for the burst under way: the station's own, and then
   up to 10 s for a channel that is busy, such as with the peer's burst. After that the request is refused as before, with
   the controller's reason. One tune at a time.
3. **The session goes on after a tune.** While the dial is on another frequency for it, nothing heard is taken for
   the station's. After a tune the modem listens afresh, since what it heard during the carrier says
   nothing about the channel. A tune that leaves the dial on another frequency leaves the station paused, as
   decision 0119 has it.
   *Changed since: a station with a modem is tuned only where it works at that moment. A tune for another frequency is refused as
   `other_frequency`, before the dial is touched. A tune waits while the radio is being set, and a choice of a frequency is refused as
   `radio_busy` from the request of a tune to its end. On a radio, a tune asked for right after another band was chosen had turned the
   dial back to the band that was left.*
   *Changed since: a dial that is there already is read and not set again. The G90 refuses the command, and may take 1.6 s for it.*
4. **Pause.** The operator pauses the station and lets it continue. The answer to Pause comes when the
   transmission under way is over and PTT was read back. While paused, frames are still heard, and a session is
   kept within the limits it has. Pause is not the emergency stop, which ends a transmission at once and needs
   a recovery. The store keeps a pause over a restart.
5. **Send anyway.** The operator may send a call or a tune that he started by hand although the busy detector
   says busy. It never applies to beacons, to answers or to a session's own traffic.
   - It covers one transmission. The repeats of a call wait for the channel as always.
   - It passes over the detector's word alone: busy, or not yet quiet for the listen period. Every other check stays, and
     so does a channel that was never assessed.
   - For a call, the port gives the runtime the operator's word in place of the detector's until the call goes
     out or has ended. The controller keeps the detector's, so nothing else passes meanwhile.
6. **API**, for the operator: `POST /api/v1/radio/pause` and `/continue`; `anyway` in `POST /api/v1/radio/tune`;
   `POST /api/v1/sessions/{id}/send-anyway`. The page has Pause next to Stop, and Send anyway with a call that
   waits on a busy channel.

## Limits

- Nothing here was shown on a radio: that is T7.10.
- After its burst the station does not wait for the peer's answer before a tune. An answer that comes during
  the tune is lost and repeated by the protocol.
- A QSY transaction has nothing to wait for in the gateway, which has no QSY yet. The task that brings it there
  makes a tune wait for the end of the transaction (decision 0127 point 5). *Changed in 0133: it does.*
- While the modem is unavailable, a tune is refused as well (spec 13.3).
