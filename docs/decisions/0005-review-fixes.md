<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0005 Review fixes: discovery restart, gateway safety, station setup, typed contracts

- Task: none (external review, 2026-11-18)
- Status: accepted
- Wire impact: none to the frame format; one rule change in discovery (1)

## Context

An outside review of the specification, guide and T1.1 code raised about twenty
points. Each was checked against the current text. Several described problems
already resolved in revision 2 (record-ID window 7.2, credit semantics 7.7,
anti-replay bitmap 4.4, QSY recovery 12.5 and 12.6), and one was wrong: the
record ACK timer already caps the timeout after the backoff multiplier, as its
test shows. The points below were real.

## Decisions

1. **Discovery restart (spec 4.4, rev 6).** Receivers dropped a source's
   discovery anti-replay state only when its presence TTL expired. A station
   restarting earlier picked a new random sequence that, about half the time,
   looked older than the stored one, so its beacons, requests and RESUMEs were
   discarded as stale for up to a whole TTL. Now the state expires after a
   discovery idle limit (simulation default 120 s), and a station stays silent
   on discovery for that limit after start-up. The limit only needs to outlast
   link retransmissions and delivery delays. New conformance test A06 (M3).
   Recovery is unaffected: a restarted responder answers RESUME after its
   silence, inside the initiator's 180 s budget.
2. **Bounded busy deferral (spec 6.2).** Waiting for a busy channel ends at a
   maximum deferral (30 s); the attempt then counts as a failed try and the
   operator is told. A station never transmits because it waited long enough.
3. **Reassembly budget default (spec 7.3, 9.4):** 256 KiB of fragment bytes
   per session, so tests have a concrete limit.
4. **Duty cycle and health during transmission (spec 13.3).** Two limits:
   maximum continuous key-down from the link profile, and cumulative airtime
   per rolling window (10 minutes, fraction per radio). All airtime counts.
   Health is monitored during transmission, not only before it.
5. **Layered PTT release (guide 4).** Watchdog, emergency release, fail-safe
   PTT line, the radio's own time-out timer, and start-up verification. PTT on
   a serial RTS/DTR line drops when the process dies; CAT-keyed PTT does not,
   so station setup prefers a hardware line.
6. **Validation levels (guide 4).** The RF-problems table states whether each
   handling is verified by unit, simulator, hardware-in-the-loop or RF tests.
7. **Station setup (guide 1, 4.1).** One-time setup in the gateway shared by
   every application: radio profiles as a thin layer over Hamlib, discovery by
   stable device identity with audio pairing through the USB tree, a declarative
   station file, an invisible `rigctld`, and a setup wizard. Applications see
   radio state but never ask to transmit. First task after the M5 gate.
8. **Lessons table (guide 3).** PACTOR: combining stays in the modem. VARA:
   technical and governance lessons split. Reticulum: encryption rules depend
   on the country.
9. **Typed contracts (guide 6).** `Machine[S, E]` and `Step[S]` are generic,
   so a machine cannot receive another machine's state or events (a test runs
   mypy on a counterexample). `AppProfile.own_params` and `Channel.peer_params`
   are read-only mappings. Adapter timestamps are in the gateway's injected
   clock domain. `Frame.body` becomes a union in T1.5. The package now ships a
   `py.typed` marker, which the mypy test showed was missing.
