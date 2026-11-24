<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0019 Pyrsos-SIM burst format and loopback adapter

- Task: T2.3
- Status: accepted
- Wire impact: none (below Pyrsos frames)

## Decisions

1. **Profile parameters in one place.** `adapters/sim/profile.py` holds the
   Appendix A values (MTU, discovery maximum, frames per burst, burst limit,
   anti-replay window, modes and rates, preamble) and the adapter
   capabilities. A test checks them against `docs/registry/link-profiles.toml`.
   The fake adapter now takes its capabilities from here.
2. **Airtime.** `airtime_ms` is the A.2 model, rounded up to whole
   milliseconds, so a burst is never shorter on paper than on air.
3. **Burst codec.** `encode_burst` and `decode_burst` implement A.3. A data
   burst has 1 to 8 frames of 1 to 256 bytes each and must fit the 10 s burst
   limit in its mode; in the robust mode that allows 356 burst bytes, so two
   frames at most when one fills the MTU. Rate bursts are 4 bytes in mode 0.
   Anything else raises `BurstError`. The decoder does not check airtime,
   which is the sender's limit.
4. **Loopback adapter.** A `LoopbackLink` carries every burst from one adapter
   to all others attached to it, through the burst codec, so frames arrive
   with exactly their sent boundaries. Each adapter sends its jobs in order,
   one burst per job, robust jobs in the robust mode and others in a
   configurable data mode. The full lifecycle is reported, starting on the
   event loop after `submit()` returns. A job the profile cannot carry fails
   with category `config`. A burst that does not decode becomes `RxFailure`;
   rate bursts are ignored until rate control (T4.9).
5. **No channel effects.** The loopback link loses, delays, duplicates and
   reorders nothing, and no time passes. Channel models (T2.4) and the
   discrete-event simulator (T2.5) add these.
