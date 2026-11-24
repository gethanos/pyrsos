<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0017 Fake adapter with scripted events

- Task: T2.2
- Status: accepted
- Wire impact: none

## Context

State-machine and transport tests (M3, M4) and the M2 gate (K01 to K03) need
an adapter whose behaviour the test controls exactly, with no real time and
no threads, including adapters that fail or misbehave.

## Decisions

1. **Test-driven, not time-driven.** `FakeAdapter` never emits anything on its
   own. A submitted job gets a script, the list of lifecycle states it will
   report; `step` emits the next state of one or every open job, `finish` runs
   them to the end. `receive`, `receive_failure`, `health` and `metrics` inject
   the other adapter events. Tests read events with `drain()` or the async
   `events()` iterator, which ends on `close()`.
2. **Scripts.** The defaults are the full spec 3.5 lifecycle, with `link_acked`
   when the capabilities declare link ARQ; `TX_FAILS` is the K02 case. A script
   is a function of the job ID and job, so one fake can fail some jobs and not
   others. The fake does not validate scripts: an illegal one is emitted as
   written, which is how tests feed `JobTracker` a broken adapter.
3. **Contract details.** `submit` emits nothing, honouring the Guide 6.4 rule
   from decision 0016; it refuses with `QueueFull` at `max_queue`, counting jobs
   not yet on air. `cancel` ends an open job with `bytes_on_air` true once it
   reported `tx_started`. `open` reports `ready`, or `failed` with category
   `config` for a profile it does not support. A mypy check proves the fake
   implements `ModemAdapter`.
4. **Clock.** Events are stamped from the injected clock (Guide 6.4).
   `link_api` re-exports the `Clock` protocol, because adapters may not import
   the codec. Tests use `tests/manual_clock.py` until the simulator clock
   arrives with T2.5.
5. **Pyrsos-SIM capabilities.** `pyrsos_sim_capabilities()` builds the
   Appendix A values once for every test that needs an adapter.
