<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0099 Frequencies and retuning in the simulator

- Task: T6.2
- Status: accepted
- Wire impact: none

## Context

QSY (spec 12) moves a session to another frequency, so the simulator must know which frequency
each station is on, what a station hears while it retunes, and that bursts on different
frequencies neither reach nor disturb each other. Until now every station was on one channel.
The radio's dial belongs to the gateway (`Ptt.dial`, decision 0090), and the import rules keep
the simulator independent of the gateway, so the simulator keeps its own record of each
station's frequency; whatever composes a simulated station drives it.

## Decisions

1. **Every station has a dial frequency,** in Hz, as spec 12.1 defines it. A station starts on
   the channel's discovery frequency, 7.1 MHz by default: a simulation value, not a
   recommended calling frequency.
2. **Retuning.** `Channel.tune(station, dial_hz, at_ms, settle_ms)` moves a station to a new
   dial at `at_ms`; it settles `settle_ms` later. While it settles, the station is on no
   frequency: it hears nothing and must not transmit. `SimAdapter.retune(dial_hz)` retunes its
   station now with the station's settle time, 500 ms by default, set per station.
3. **A burst is on its sender's frequency.** The channel takes the sender's dial when the burst
   starts. Transmitting while settling, or retuning during one's own transmission, is a fault in
   the code that drives the station, and the channel refuses it.
4. **Hearing needs the same frequency throughout.** A receiver hears an arrival only if it was on
   the burst's frequency, settled, from the start of the arrival to its end; otherwise the
   arrival does not exist for it: no record, no event, no busy indication. *Corrected in 0100:
   no reception record or event; the busy detector follows point 5, so a station that was on
   the frequency when the arrival began senses it until it retunes.* Deafness and
   collisions (decisions 0097, 0098) apply only to arrivals on the receiver's frequency, and
   only arrivals on the same frequency collide with each other, including one the receiver
   cannot hear itself because it began before the receiver settled: its signal is there all the
   same. Retuning during an arrival loses it. Frequencies are equal or different;
   adjacent-channel effects are not modelled (decision 0097).
5. **The busy detector follows the dial.** It counts an arrival only if its station was on the
   burst's frequency when the arrival began. A retune clears what it counted, and it reports its
   assessment when the station has settled; an arrival already under way on the new frequency
   is sensed from the next one on.
6. **Captures** get a `tune` record when a station retunes, with the new dial and the settle
   time. Capture format version 2 has no release yet, so the record joins version 2.
7. **Lost-to senders.** A `collided` record's `with`, and `Reception.lost_to` (named `overlapped`
   before), name the senders whose overlapping arrivals the burst did not beat by the capture
   margin, not every sender it overlapped (decisions 0097 point 10, 0098 point 3).
