<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0044 Scheduler

- Task: T4.8
- Status: accepted
- Wire impact: none

## Decisions

1. **Invariant.** Under continuous bulk traffic, interactive traffic and the
   retransmissions of admitted records get their turn within a bounded time,
   subject to the adapter's burst size and channel access. Nothing is promised
   on a channel that never comes free.
2. **Five lanes, served in strict order:** control (session, ACK, probe, recovery,
   discovery, channel and identification frames); retransmissions of admitted
   records and RECORD_CANCEL (`Resend`); then new data in the class of its
   channel's application, interactive, normal, bulk (spec 7.9). Applications get
   their class from `RuntimeConfig.priorities`; normal when unset.
3. **Order kept where it matters.** Each lane is first in, first out per flow (a
   session and channel), so frames that depend on each other keep their order: a
   record's fragments, a cancel behind them (withdrawn anyway, 0042), a session's
   first frame behind the SESSION_ACCEPT that created it.
4. **Fairness by airtime.** Within a data class, flows share the channel by deficit
   round robin with a quantum of one MTU, charged by frame size. With one mode in
   use, airtime is proportional to bytes; the charge becomes airtime per byte of
   the current mode when modes change (T4.9). The promise is that no application
   is shut out, not equal throughput.
5. **Link quality.** `set_link_quality`: fair pauses bulk, poor pauses normal too;
   control, retransmissions and interactive traffic stay eligible (spec 7.9, 11.6).
6. **Burst size from the adapter.** The adapter declares its frames per burst
   (`AdapterCapabilities.frames_per_burst`, 1 to 255, refused otherwise); Pyrsos-SIM
   declares 8. The record sender takes it from the runtime instead of a constant:
   it keeps at most one burst of new parts queued and polls at least once a burst.
7. **POLL at each record's end.** The sender also polls on the last part of every
   record, so a short record is acknowledged at once instead of after a train of
   bulk data. With it, chat messages sent once a minute beside a bulk transfer of
   16 records in flight complete within 60 s; without it, up to 84 s.
8. **ACK before the probe reply.** The record receiver now sees a frame before the
   session machine does, so its RECORD_ACK is queued before the LINK_PROBE_REPLY,
   as spec 5.3 asks of an answer to a POLL. Before, the reply went first, the asker
   took the floor back after hearing it and transmitted over the ACK.
9. **Evidence.** Five records each over 120 seeds of a channel with loss,
   duplication, reordering and jitter: every one delivered once and ACCEPTED at its
   sender.

*Changed in 0124: where a burst carries fewer than four frames, the sender polls every four parts, not once a burst (point 6).*
