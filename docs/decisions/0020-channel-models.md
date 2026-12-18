<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0020 Channel models

- Task: T2.4
- Status: accepted
- Wire impact: none

## Decisions

1. **Paths.** A `Channel` connects named stations. Each direction of each pair
   is a path with its own `PathModel`, which makes asymmetric paths the normal
   case; `set_link` sets the same model on both directions, as two
   independent paths. A burst sent by one station goes through every path from
   it, so all stations on the channel can hear it.
2. **Order of effects per burst:** Gilbert-Elliott fading, independent loss,
   delay plus uniform jitter, reordering, duplication. Reordering holds a
   burst back by a fixed extra delay, so later bursts overtake it; a duplicate
   arrives after the original by up to a configured delay. A burst keeps its
   duration.
3. **Fading in continuous time.** The good and bad states last exponentially
   distributed times with configured means, so fade length is set in seconds
   whatever the traffic rate. A burst takes the state at its start and is lost
   with that state's probability; the chain starts in its stationary
   distribution.
4. **Half-duplex deafness** is checked on arrival: a station that transmitted
   at any time during the arrival, the edges included, hears nothing. The
   channel records every transmission; `forget_before` bounds that record.
5. **Determinism.** Each path has its own `random.Random`, seeded from the
   channel seed and the path's endpoints. The same seed gives the same
   deliveries, and adding a station or path never changes another path.
   Transmissions on a path may not go back in time. *Corrected in 0097: a path's
   conditions no longer depend on the traffic sent through it; its fading
   timeline has its own stream, and each burst's effects are keyed by the seed,
   the path and the burst's send time.*
6. **Statistical tests** use fixed seeds and tolerances from the sampling
   error: binomial counts within five standard deviations, and fading
   averages within 5 % (loss share) and 2 % (loss run length, including
   fades that merge across a short good gap).
