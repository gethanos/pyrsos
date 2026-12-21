<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0103 QSY in the station runtime

- Task: T6.4
- Status: accepted
- Wire impact: none

## Context

The QSY machines of decisions 0101 and 0102 are pure. The station runtime runs them: it routes
their frames and job outcomes, applies the send rule of `Phase.QSY`, and owns the one radio the
station has. Decision 0101 states what a station does; it leaves to the runtime how the
transport stops new records, when a retune may start, and when the station returns to the
discovery frequency. Running two stations in simulation also showed that the COMMIT delay of
0102 point 3 is short: with every COMMIT_ACK lost, the last repeat fell after the instant.

## Decisions

1. **Settings.** A station has QSY only with QSY settings in its runtime configuration;
   offering the QSY capability without them is a configuration error. A session gets a QSY
   machine when QSY was negotiated. The gateway configures none until RF trials (0101
   point 2).
2. **One route.** A QSY frame reaches the QSY machine only through the session machine's
   `ToQsy`; a PROPOSE goes with the station's dial and whether the session is its only one.
   The job outcome of every frame of the session, on the air or not, goes to its QSY machine.
3. **No new records while moving.** From `Quiesce` until the session leaves `Phase.QSY`, a new
   record of the session does not start: `send_record` answers None and the session's
   channels are not offered, as for a session not connected, so an application keeps the
   record for later. `Quiesced` follows once no record of the session awaits an
   acknowledgement. In `Phase.QSY` the record timers wait, as in recovery (decision 0072).
4. **The send rule.** In `Phase.QSY` only the transaction's frames go out: QSY frames,
   LINK_PROBE and LINK_PROBE_REPLY with a transition ID, and DISCONNECT_ACK. Discovery frames go
   out only on the discovery frequency and while no session is in `Phase.QSY`. A request heard
   off the discovery frequency is ignored. *Corrected in 0104: RESUME and RESUME_ACK, though
   discovery frames, belong to a session and go out wherever it is, so a moved session can
   recover on its working frequency; the rule holds for the other discovery frames.*
5. **One retune at a time, never keyed.** A retune asked for while a burst is on the air starts
   when the burst ends, and the port starts it once PTT is off. From the request until the
   radio has settled, nothing is sent from the station. Copies of the transaction's frames still
   queued belong to the old frequency and are withdrawn when the retune starts.
6. **The return.** Once no session is open and the closed session's last frames, its
   DISCONNECT_ACK and final CALLSIGN_ID, have gone out, the station returns to the discovery
   frequency. A failed return leaves it stranded, as a failed return of the QSY machine does:
   it sends nothing. In simulation a stranded station stays so; the operator's action that
   clears it comes with the gateway's QSY support.
7. **A repeated COMMIT's delay.** The runtime sets a repeated COMMIT's remaining delay when it
   hands the frame to the radio: the instant less the expected TX completion, which the port
   gives from the link profile's timing, rounded down to 100 ms. The first COMMIT carries the
   whole delay.
8. **The delay.** Each repeat follows the previous COMMIT's job end by a response wait (0102
   point 1), so each takes a response wait and a COMMIT airtime. The delay is the COMMIT retries
   times both, plus one COMMIT airtime and the margin, rounded up to 100 ms: 57 s in
   simulation. Decision 0102 point 3 carries a correction marker.
9. **The simulated radio's dial.** The simulated stations' transmit controller checks every
   burst at the radio's dial, which starts on the simulation's discovery frequency, in a
   permitted band of 7.0 to 7.2 MHz; it used to check a fixed 14.1 MHz that no channel used.
