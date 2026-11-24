<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0021 Discrete-event runner, station clocks, capture and replay

- Task: T2.5
- Status: accepted
- Wire impact: none

## Decisions

1. **Runner.** `Simulation` owns true time and a heap of timed actions. `run`
   takes the earliest action, sets true time to its due time and calls it;
   actions due at the same time run in scheduling order. Scheduling in the
   past is refused. Nothing in a run depends on wall-clock time.
2. **Randomness.** All randomness comes from the run's seed: the channel's
   per-path streams (decision 0020) and `rng(name)`, a separate stream per
   named component, such as backoff jitter or Session ID halves later.
3. **Station clocks.** Each station reads true time through a `StationClock`
   with an offset and a drift in parts per million, rounded down to whole
   milliseconds, and optionally a UTC base (none means no synchronized time).
4. **Simulated adapter.** `SimAdapter` implements `ModemAdapter` over the
   channel. It sends one burst per job, one at a time, robust jobs in mode 0
   and others in its data mode: PTT on, 50 ms latency, the A.2 airtime, then
   20 ms before the next burst (A.4). A burst arrives at the end of its
   delivery; a station that was transmitting during the arrival misses it,
   and the frame is never delivered later. The channel's deafness interval is
   the burst on air, not the PTT latencies around it.
5. **Capture format.** `.pyrcap` is JSON Lines: a header with the format
   version, seed and profile, then one record per frame sent (`tx`), received
   (`rx`) or missed while transmitting (`deaf`), with true time `t`, the
   station's clock, mode, the frame in hex and, for arrivals, the sender. Keys
   are sorted and written without spaces, so the same seed gives
   byte-identical captures. A field capture has the same records without `t`.
6. **Replay.** `ReplayAdapter` replays the frames one station heard, with
   their clock times and modes, as adapter events and without the channel.
   Jobs submitted to it are recorded and reported sent when the test calls
   `complete_sent`.
7. **Synchronous core.** The runner is synchronous; the adapter's async
   methods do not wait on anything. Driving the asyncio transport runtime
   under simulated time is part of T3.6.
