<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0148 The station's own beacons

- Task: T7.18
- Status: accepted
- Wire impact: none

## Context

The gateway on a real radio sent no beacons (decision 0119, point 20) and had no way to turn them on. A station was therefore seen
by others only once it had called or answered, and two operators who had arranged nothing did not find each other.

The scheduler (spec 6.2, decision 0129) was made for a channel with many stations. A station that hears nobody would send a beacon of
1.4 s about every half a minute, and one of 2.5 s about every 50 s. Both are within the target of 5%, and far more than anyone needs to see
that a station is there.

## Decisions

1. **"Let other stations see this one" is on the page,** under the stations. It is off until an operator turns it on, since the
   station then transmits by itself. The choice is kept in the store and holds over a restart.
2. **At least ten minutes pass between two beacons of a station.** The mean interval is the longer of the formula's and 13 minutes
   20 seconds, so that with the 25% of spec 6.2 a beacon follows the last one after 10 to 17 minutes. With many stations the formula asks for
   more, and holds. The specification gives the least interval, so this is within it.
3. **The time counts from when a beacon was on the air,** not from when it was due. Turning beacons off and on does not bring the next one
   nearer.
4. **The first one does not wait ten minutes.** After the silence of two minutes that follows a start (spec 4.4) it goes out within the
   formula's interval.
   *Changed in 0149: after a restart too it waits for what is left of the ten minutes since the last one.*
5. **The TTL follows the interval:** 2.5 times the mean, 33 minutes, so a station stays in the others' lists although one beacon is lost.
6. **A beacon that was not sent is tried again after the formula's interval,** not after ten minutes: when the channel stayed busy for the
   maximum deferral, or the burst broke off.
7. **One beacon waits at most.** While the station is paused, or a session has moved it to another frequency, the newest one waits and goes out
   afterwards. Turned off, one that waits is withdrawn.
8. **Nothing makes a beacon go out on a busy channel.** "Send anyway" is not for it (decision 0130).
9. **It announces the link profile and nothing about the place:** no locator. For a callsign of up to seven characters it fits the shortest burst.
   *Changed in 0171: an operator may have it say his locator.*
10. **The API** has `GET` and `POST /api/v1/beacon`: whether beacons are on, whether one waits, and when the next is planned. Only an
    operator changes it.

A station with release 0.3.0 hears these beacons and lists the station; it sends none itself.

## Limits

- Tested in simulation, with the modem of the simulator and with Pyrsos-DATAC. No beacon has been sent through a real radio.
  *Corrected in 0150: on 2026-12-28 a Xiegu G90 sent two on 14.113 MHz, 13 minutes 41 seconds apart, by the gateway's log.*
- Whether a station may transmit by itself, and for how long unattended, is for its operator to know. The regulatory review of M8 covers
  beacons too.
