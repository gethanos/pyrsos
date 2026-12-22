<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# M6 performance report: many stations and QSY in simulation

- Task: T6.7
- Commit measured: `main` 89e19b5, unchanged; the corrected scenario of decision 0108 on top of it
- Link profile: Pyrsos-SIM (spec Appendix A); nothing here is measured on hardware

## Summary

On twelve simulated stations, correctness held in every run: 6,000 runs, no violation of the
criteria of decision 0106 point 1. QSY meets decision 0106 point 3 in both forms of the
scenario: it delivers more records, connects no fewer pairs and takes most traffic off the
discovery frequency. The reliability targets of decision 0106 point 2 are not met in any
configuration. The closest is QSY with sessions asked to move after they connect: 98.3% of
records accepted (target 99%), 84.7% of runs with at least 99% of their records accepted
(target 99%), and 96.2% of runs with every pair connected within 10 minutes (target 99%).
The targets stay as decided. With QSY, almost every lost record belongs to a pair that never
moved off the discovery frequency (see Where the shortfall comes from).

The M6 gate of spec 15.2 also asks for beacon occupancy within its target and for glare to be
resolved. Glare is resolved. Beacons stay within 5% on average, but not at every station, so
that part of the gate is not met either.

## Scenario and method

The scenario is the one of decision 0105: six pairs, twelve stations, on one discovery
frequency. A pair's own path is always audible, any other path with a chance of 0.7, so
stations that cannot hear each other occur; each path has a signal-to-noise ratio between 5
and 25 dB. All pairs call within 30 s, two of them call each other at the same time, and a
pair whose setup fails calls again after a drawn wait. Each pair submits five records each
way over 25 minutes, all submitted by minute 27; every session is closed at minute 30. The
receiving application accepts every whole record.

Three configurations were run on the same 2,000 seeds (1 to 2,000):

| Configuration | Moves |
| --- | --- |
| Without QSY | none |
| With QSY, scenario of decision 0105 | each initiator is asked to move 90 s after its call, if connected by then |
| With QSY, scenario of decision 0108 | each session is asked to move 90 s after its pair connects |

The two QSY configurations answer different questions. The first measures QSY when the move
is requested at a fixed time after calling; a pair that connects later than that is never
asked. The second measures QSY when every connected session has the chance to move.

## Metrics

The metrics are those defined in the Guide for T6.7, measured over the traffic window, from
the first call to the close at minute 30:

- **Delivery ratio:** records accepted before the close over records submitted. Every
  submitted record counts, including those never started.
- **Latency:** from a record's submission to its ACCEPTED outcome, for accepted records only.
  Records not accepted are counted separately, never as a latency.
- **Airtime per accepted record:** the airtime of every transmission in the window, collided
  ones included, over the records accepted.
- **Collision rate:** collided arrivals over arrivals heard, arrivals at a transmitting station
  excluded. Given for all arrivals at all stations, and for arrivals at the intended peer.
- **QSY control airtime:** the airtime of QSY frames, of LINK_PROBE and LINK_PROBE_REPLY that
  carry a transition ID, and of RESUME with cause 1, per transaction; failed transactions
  included and also given separately.
- **QSY interruption time:** for each transaction, from the first QSY_PROPOSE on the air to
  the session being connected again, through recovery where the move failed.

## Results

| | Without QSY | QSY (0105) | QSY (0108) |
| --- | --: | --: | --: |
| Runs with a correctness violation (0106 point 1) | 0 | 0 | 0 |
| Delivery ratio | 75.0% | 94.0% | 98.3% |
| Runs with at least 99% of their records accepted | 3.6% | 56.0% | 84.7% |
| Runs with every pair connected within 10 min | 86.3% | 95.0% | 96.2% |
| Records accepted within 5 min of submission | 59.1% | 88.2% | 95.3% |
| Records accepted within 10 min of submission | 70.2% | 92.5% | 97.7% |
| Latency, 50th / 90th / 99th percentile | 80 / 500 / 962 s | 18 / 192 / 694 s | 17 / 93 / 519 s |
| Airtime per accepted record | 31.3 s | 18.2 s | 14.8 s |
| Collision rate, all arrivals heard | 0.394 | 0.322 | 0.318 |
| Collision rate, at the intended peer | 0.408 | 0.242 | 0.177 |
| Bursts on the discovery frequency | 924,591 | 589,549 | 404,358 |

QSY transactions:

| | QSY (0105) | QSY (0108) |
| --- | --: | --: |
| Transactions per run | 3.07 | 5.35 |
| Moved | 5,618 (91.6%) | 9,697 (90.6%) |
| No answer to the proposal, session stayed | 432 | 852 |
| Rendezvous failed, session went into recovery | 81 | 151 |
| Interruption of a successful move, 50th / 90th percentile | 85 / 111 s | 72 / 106 s |
| Interruption of a failed transaction, 50th / 90th percentile | 71 / 151 s | 76 / 160 s |
| Control airtime per transaction, moved / failed | 9.3 / 8.0 s | 8.5 / 7.9 s |
| Control airtime, share of all airtime | 2.8% | 5.1% |

Records not accepted, by outcome:

| Outcome | Without QSY | QSY (0105) | QSY (0108) |
| --- | --: | --: | --: |
| Not accepted, in total | 29,975 | 7,188 | 2,018 |
| DELIVERY_UNKNOWN: sent, no final answer | 63.4% | 63.2% | 64.6% |
| NOT_SENT: never sent before the close | 26.6% | 22.4% | 22.8% |
| REJECTED by the receiving station | 7.6% | 9.8% | 10.1% |
| Never started before the close | 1.5% | 3.5% | 1.5% |
| Accepted only after the close | 0.8% | 1.0% | 1.0% |

NOT_SENT records never left their sender, so an application can submit them again without
risk of a duplicate. A record whose delivery is unknown may have arrived. Pyrsos-IM can send
it again safely, because its inbox refuses a message it already holds, by sender and message
UID. Applications without such a check must provide their own.

## Against decision 0106

1. **Correctness:** met in all three configurations.
2. **Reliability:** not met. The measured values are in the first table; the closest
   configuration, QSY (0108), is 0.7 points below the overall delivery target, 14.3 points
   below the per-run target and 2.8 points below the connection target. A run has 60 records,
   and one lost record leaves 98.3%, so a run reaches 99% only when every record is accepted.
3. **QSY effectiveness:** met in both QSY configurations. Over all seeds, QSY (0105) accepts
   112,812 records against 90,025 and QSY (0108) 117,982. Pairs connected within 10 minutes
   number 11,896 and 11,920 against 11,704, and bursts on the discovery frequency fall from
   924,591 to 589,549 and 404,358. Seed by seed, QSY (0105) is better on 1,836 seeds, equal on
   118 and worse on 46 (at worst 12 records fewer); QSY (0108) is better on 1,912, equal on
   76 and worse on 12 (at worst 6 fewer).

## Beacons and glare

Beacon occupancy as each station hears it: its own beacons and those of every station whose
path to it is audible, collided ones included, over the traffic window (seeds 1 to 300, the
QSY runs as in decision 0108). The target of spec 6.2 is 5%.

| | Without QSY | QSY (0108) |
| --- | --: | --: |
| Mean over stations | 4.7% | 2.4% |
| Highest at one station | 7.5% | 7.4% |
| Stations above 5% | 34% | 2% |

About 41% of beacon arrivals are lost to collisions or to a station's own transmission.
Stations then count fewer others than they could hear, 7.9 of 9.0 on average without QSY, both
counting the station itself, and a lower count shortens the interval of spec 6.2.

Glare is resolved: every pair whose stations call each other at the same time connected, 4,000
of 4,000 over the 2,000 seeds with QSY (0108), 3,971 of them within 10 minutes.

## Where the shortfall comes from

### With QSY

Following every pair over the 2,000 seeds of QSY (0108) (decision 0106 point 4):

| Pairs | Number | Records not accepted |
| --- | --: | --: |
| Moved to their working frequency | 9,697 | 1 |
| Stayed on the discovery frequency | 2,303 | 2,017 |

The losses gather in few runs: 1,694 runs lost nothing, and 70 runs lost ten records or more,
1,285 together. Each of those 70 had at least three pairs that did not move, and 68 had at
least four. The pairs that stay share one frequency and collide with each other; one pair
failing alone is not the pattern, and only 14 pairs lost all ten of their records.

Why pairs did not move:

| Reason | Pairs | Records not accepted |
| --- | --: | --: |
| The session was not connected when the one request to move came | 1,300 | 1,078 |
| No answer to the proposal | 852 | 786 |
| Rendezvous failed | 151 | 153 |

In 1,240 of the 1,300 the session was in link recovery. The scenario asks each pair to move once,
and spec 12.5 leaves another attempt to the operator.

The records of the 70 runs that were not accepted: 382 never sent, 375 delivered but not
acknowledged, 329 received in part, 161 not received at all, 31 never started, 7 accepted after
the close.

To test this explanation, the same seeds were run with one change to the scenario: a pair that
has not moved is asked again every 2 minutes. The protocol is the same.

| | Asked once (0108) | Asked again |
| --- | --: | --: |
| Runs with a correctness violation | 0 | 0 |
| Delivery ratio | 98.3% | 99.6% |
| Runs with at least 99% of their records accepted | 84.7% | 90.5% |
| Runs with every pair connected within 10 min | 96.2% | 96.9% |
| Runs that lost ten records or more | 70 | 6 |
| Pairs that moved, of 12,000 | 9,697 | 11,987 |

This variant was chosen after the results were known, so it explains the shortfall and is not
judged against decision 0106. Its per-run and connection figures are below the targets too.

### Without QSY

Measured on seeds 1 to 10 at six pairs, following every record that was not accepted:

- **Records delivered but never acknowledged** were 28% of the failures: the record reached
  the receiving application, and the answer was lost on the way back.
- **Records that reached the receiver only in part** were 34%, and 14% never reached it.
- **Records held back by the congestion window until the close** were 25% (decision 0107).
- **The weakest pair is a different pair on almost every seed.** Its share of accepted records
  follows the quality of its link (correlation +0.50 with its signal-to-noise ratio) and how
  late it connected (-0.42); being one of the pairs that call each other at the same time does
  not predict it. Weak links use slower modes with longer frames, and pairs that connect late
  have less time; how much each contributes was not measured separately.

The pacing of decision 0107 accepts more records than fixed pacing at similar airtime. At six
pairs without QSY (seeds 1 to 10), 0107 accepted 415 of 600 records at a mean channel occupancy
of 0.83; a fixed window of one part accepted 371 at 0.74, and a fixed window of two 358 at 0.89.
Without pacing, 291 at 1.09.

## Operating envelope on one frequency

Without QSY, pairs sharing one frequency, the same scenario at fewer pairs (seeds 1 to 10):

| Pairs | 2 | 3 | 4 | 5 | 6 |
| --- | --: | --: | --: | --: | --: |
| Records accepted | 200 of 200 | 295 of 300 | 383 of 400 | 407 of 500 | 415 of 600 |

Ten seeds show the trend; they do not support a reliability figure.

## Pairs sharing working frequencies

In the runs above each pair moves to a working frequency of its own. Here the six pairs move to
fewer, asked again every 2 minutes as in the variant above (seeds 1 to 200, no correctness
violation):

| Working frequencies | 6 | 3 | 2 | 1 |
| --- | --: | --: | --: | --: |
| Pairs on each | 1 | 2 | 3 | 6 |
| Records accepted | 99.8% | 99.3% | 98.2% | 83.9% |
| Runs with every record accepted | 92.0% | 88.5% | 73.0% | 8.0% |
| Pairs with all ten records accepted | 98.5% | 97.8% | 94.1% | 53.1% |
| Pairs with five or fewer accepted, of 1,200 | 1 | 7 | 16 | 150 |
| Fewest accepted by one pair, of 10 | 4 | 0 | 0 | 0 |

The totals hide single pairs: with two pairs on a frequency 99.3% of records are accepted, and
still one pair or more had none accepted. The figures describe this traffic, ten records a pair
over 25 minutes; they are not a limit on how many stations a frequency can carry.

## COMMIT timing

A successful move interrupts a session's data for a median of 72 s in QSY (0108). Most of this
is the COMMIT delay of decision 0103 point 8, 57 s in simulation. It is longer than the minimum
of spec 12.3, because the runtime spaces the COMMIT repeats a full response wait apart where the
minimum counts only turnarounds. The delay is computed from the profile's airtimes and response
waits, which a real modem will change. The spacing stays as it is and is decided again with the
timing of the first real link profile in M7.

## Open issues carried into M7

1. **Answers under contention.** Records that arrived but whose acknowledgement never reached
   the sender are 28% of the failures in the ten-seed study without QSY, and 29% in the 70 worst
   runs with QSY.
2. **Connecting under contention.** Pairs that connect late lose much of their time;
   3.8% of runs with QSY (0108) leave a pair unconnected after 10 minutes.
3. **Records still queued at the close.** Part of this is the scenario's own deadline, with
   records submitted up to minute 27; the transport sets how long records wait, so delivery
   time is reported as a transport measure.
4. **COMMIT timing,** as above.
5. **Leaving a busy discovery frequency.** A pair whose move fails or cannot start stays where
   the contention is. Whether an application asks again by itself is not decided.
6. **Sessions one side has closed.** A responder keeps a session for up to about 18 minutes after
   its peer closed it unheard (spec 8.2, 8.3). If the peer calls again meanwhile, the old session
   counts as another one and the new session cannot move (decision 0101 point 16). In a variant
   where initiators call again at once, not counting it changed delivery by less than 0.1 point.
7. **Beacon occupancy.** Lost beacons lower the station count, which shortens the interval.

Issues 1 to 4 and 7 are measured again with the first real modem before any protocol change is
decided, since they depend on collisions and busy detection. Issues 5 and 6 do not depend on the
modem.

## Limits

- Everything here runs on the simulated link profile. A simulated station senses a burst when it
  arrives, after the path's delay, up to 1.1 s with its jitter. That delay is longer than a radio
  path's and stands in for a modem's detection latency, which is not yet measured. The results
  depend on it, and a real modem may do better or worse.
- Path loss in the simulator is a fade below detection: a lost burst does not interfere, while
  a burst that arrives but cannot be decoded does. The twelve-station runs use no random loss.
- One scenario family: one topology model, one traffic mix, one noise model.
- The constants of decision 0107 are first values, not tuned.
- The studies of beacons, of where records are lost, of moves asked again and of shared
  frequencies used diagnostic scripts that are not in the repository.
