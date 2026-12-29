<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0024 Beacons, presence and channel access

- Task: T3.2
- Status: accepted
- Wire impact: none

## Decisions

1. **Beacon interval.** The mean interval is N x T_b / C (spec 6.2), rounded up
   to whole milliseconds, with N this station plus the stations heard recently.
   Each interval is drawn uniformly from 0.75 to 1.25 times the mean through
   `StartBackoff`, so the machine stays pure. The advertised TTL is 2.5 times
   the mean interval, rounded up to whole seconds, at most 65,535 s. T_b and C
   are configuration (simulation defaults 2.0 s and 5 %).
2. **First beacon.** Beacons are off until the operator turns them on (Guide
   4). The first one comes after the start-up silence, at a random point within
   one interval, so stations started together do not beacon together.
3. **Start-up silence for all discovery frames.** *Changed in 0161: not for a
   gateway that goes on with its last numbers.* `StartupSilence` tells the
   runtime to hold every discovery-envelope frame, not only beacons, until the
   discovery idle limit after start-up has passed (spec 4.4). Session-envelope
   frames are not affected.
4. **Presence.** Any valid frame refreshes a station; a beacon also sets its
   TTL. Until a station's beacon is heard its TTL is 300 s, the keepalive
   interval. Stations are recent within their TTL, stale after it, and forgotten
   after a retention time of 24 hours. Reachable requires a completed two-way
   exchange. The count of recent stations gives N for the beacon interval.
5. **Channel access.** A transmission waits until the channel has been quiet
   for the listen period (300 ms, the Pyrsos-SIM turnaround guard), then a
   random backoff of up to 2 s; a busy report during either starts the listening
   again. After the maximum deferral of 30 s the attempt fails with
   `channel_busy` and is never sent just because it waited (spec 6.2). The
   retry then follows the 6.2 backoff of the machine that wanted to send.
6. **Tests in simulated time.** `tests/sim_harness.py` executes one machine's
   actions on a simulated station: timers, seeded backoff, and frames stamped
   with the next discovery sequence number. It is test code until the transport
   runtime (T3.6) does the same. In a 10-station, 6-hour run every beacon
   interval stays within plus or minus 25 % of the formula, the mean within 2 %,
   and beacons use at most the 5 % target. A06 is tested by restarting a station
   with a new sequence that would be stale: it stays silent for the idle limit,
   and its next beacons are accepted.
