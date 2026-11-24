<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0016 Job lifecycle validator and backpressure

- Task: T2.1
- Status: accepted
- Wire impact: none

## Context

Spec 3.5 requires every adapter to report a transmit job's events in a fixed
order, omitting only those the modem cannot observe, with exactly one terminal
event, and to refuse rather than drop when its queue is full. The transport
must not trust an adapter blindly: a modem that reports `completed` twice, or
`tx_completed` after `cancelled`, would corrupt record timing and state.

## Decisions

1. **`JobTracker` in `link_api/lifecycle.py`.** One tracker per adapter holds the
   open jobs. It accepts an event only when its rank in the spec order is
   higher than the job's previous event; the three terminal events share the
   last rank, and a terminal event forgets the job, so memory follows the jobs
   in flight and any later event for it is `UNKNOWN_JOB`.
2. **Further contract checks**, each its own `Fault`:
   - `link_acked` only when the adapter declares link ARQ (`native` or
     `profile`, spec 11.3);
   - timestamps never earlier than the job's previous event;
   - an error category only on `failed`, where it is optional;
   - `bytes_on_air` present on every `cancelled` and nowhere else, and `True`
     once `tx_completed` or `link_acked` was reported;
   - a job ID unique among open jobs (reusable once the job ended);
   - a reported queue depth never above the declared `max_queue`.
3. **Violations are returned, not raised.** An illegal event is an adapter bug,
   not protocol input. `observe` returns a `Violation` and changes nothing; the
   runtime (T3.6) discards the event, counts it and reports the adapter as
   degraded. State machines never see it.
4. **Transmission evidence.** `transmitted()` is true only from `tx_started`
   onward; acceptance, queueing and PTT never count (spec 3.5).
5. **Backpressure.** `submit_job` raises `QueueFull` without calling the
   adapter when its queue depth is at `max_queue`, and passes on the adapter's
   own `QueueFull`, so a full queue is always a refusal the caller sees.
6. **No events before the ID.** `submit_job` registers the returned ID before it
   yields, and Guide 6.4 now requires that an adapter emit no event for a job
   before `submit()` returns. Together these rule out an event arriving for a
   job the tracker does not know yet.
