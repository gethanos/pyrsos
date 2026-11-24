<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0015 Antenna tuner support and the station platform

- Task: spec revision before M2
- Status: accepted
- Wire impact: none; specification rev 9

## Context

An operator must be able to have the station's antenna tuner tuned for a
given frequency. A review of station features in other HF systems (remote
clients, ALE-like frequency choice, station hardware, store-and-forward) also
raised the question of what Pyrsos itself should cover.

## Decisions

1. **Scope.** The specification defines the protocol: wire format, transport
   and the link-profile contract. The reference gateway is the station platform
   around it: radio and tuner control, the transmit controller, the store and
   the API. The protocol can be implemented without the gateway. Station
   features never enter the wire protocol.
2. **Tuner in the gateway.** An operator request names a frequency; the gateway
   sets the radio and starts the tuner through its radio control (a built-in
   tuner over CAT through Hamlib in v1). Optionally the gateway tunes before its
   first transmission on a frequency it has not tuned for. Results are
   `radio.tune_*` events. Applications never trigger tuning, as they never
   trigger transmission.
3. **A tuning carrier is a transmission.** It goes through the transmit
   controller with all its checks and counts toward the duty cycle, has its own
   maximum duration, ends when the tuner reports, and is never keyed during a
   session exchange or a QSY rendezvous. The regulatory review covers tuning
   carriers and automatic tuning.
4. **Hardware adapters.** Radio and tuner control sit behind gateway hardware
   adapters, separate from modem adapters. External tuners, rotators and
   antenna switches can be added later without touching the transport.
5. **Observations keep their frequency.** Station observations record the dial
   frequency, channel profile and link profile, so a later frequency scheduler
   or propagation view can use the history.
6. **Deferred.** How QSY treats a candidate a station cannot reach without a
   tuning carrier is settled when QSY is built (M6). Remote and mobile clients
   use the existing API and pairing rules; frequency scheduling waits for QSY
   and real modems; store-and-forward, file transfer and games are application
   profiles. None needs a change now.
