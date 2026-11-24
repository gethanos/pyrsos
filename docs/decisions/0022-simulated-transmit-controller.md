<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0022 Simulated transmit controller and the M2 gate

- Task: T2.6
- Status: accepted
- Wire impact: none

## Decisions

1. **Duty cycle.** `DutyCycle` holds the key-down limit and the permitted
   share of a rolling window (10 minutes by default). A transmission may start
   only if it fits the key-down limit and the window that ends with it; the
   window ending later is always the binding one, because earlier
   transmissions only leave it. `next_allowed_ms` finds the earliest start that
   fits, or None when a transmission can never fit. Every keyed interval is
   recorded, failed and retried bursts included.
2. **Checks in a fixed order:** inhibit, radio health, another transmission
   keyed, authorization of the channel profile, band edges of the occupied
   passband (dial plus audio passband, against the channel profile's edges),
   listen period, key-down limit, duty cycle. A refusal raises `TxDenied` with
   its reason and keys nothing. The checks run again when a grant keys,
   because time may have passed since the request.
3. **Watchdog.** A keyed grant schedules a watchdog for the planned airtime or
   the key-down limit, whichever is shorter. It unkeys a transmission still
   keyed at that time; a later exit changes nothing.
4. **PTT release and inhibit.** On exit the controller unkeys and reads PTT
   back. A radio still keyed after the unkey, a radio fault, or an emergency
   stop drops PTT by the direct path (`hard_release`) and inhibits all
   transmission until `recovered()` reads the radio back unkeyed and healthy.
5. **Injected time.** The controller reads the station's clock and schedules
   its watchdog on an injected scheduler, so the simulator runs it exactly.
6. **M2 gate.** K01 to K03 run on the fake adapter with every burst keyed
   through the simulated controller. K01 delivers a link retransmission twice
   and the receiver's anti-replay window processes it once. K02 fails an
   accepted job before transmission, shows no `tx_completed`, and sends the
   same frame again as a new job; the record sender (T4.1) extends this to a
   record-level retry. K03 shows one terminal event per job and nothing after
   it, with and without link ARQ, and `link_acked` only with link ARQ.
   `enforced_milestone` is now M2.
