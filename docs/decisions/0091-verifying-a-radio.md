<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0091 Verifying a radio

- Task: T5.8 (follow-up)
- Status: accepted
- Wire impact: none

## Context

Every radio profile carries `verified_by`, the callsigns that checked it on real hardware
(decision 0084), but what checking a radio meant was never written down. The Xiegu G90 has now
been through the radio-side tests of T5.8 stages 2b and 2c (decisions 0089 and 0090), and other
radios need a way through the same tests without the maintainer's station.

## Decisions

1. **`verified_by` names who ran the radio-side procedure.** That procedure is "Verifying your
   radio" in TESTING.md: the wizard, the PTT test with each PTT method, the program killed while
   the radio transmits, the USB connection lost while it transmits, the gateway through a USB
   loss, and the built-in tuner where there is one. The results are recorded in
   `docs/radios/<profile>.md`. A callsign says what was measured, not that every way of using the
   radio is safe.
2. **The procedure records what the radio does; it fails only the gateway.** A radio is not failed
   for being what it is: one that stays in transmit after the program dies, with PTT by CAT and no
   transmit time-out timer, is recorded as such, so that the next operator prefers RTS or DTR. A
   step fails only when the gateway transmits without the operator's typed confirmation or tune
   request, reports PTT released while the radio still transmits, tunes outside the allowed
   bands, or leaves `rigctld` running after it ends; that is reported as a bug.
3. **Turnaround and duty cycle are outside it.** They need a modem to measure, and stay
   conservative defaults in every profile, verified or not, until then.
4. **Results arrive as an issue and stay as a record.** The **Radio verification** issue form
   carries the procedure's steps. Accepted results become the radio's record, or are added to it
   for another interface, PTT method, firmware or Hamlib version, and the callsign goes into the
   profile. A test keeps the two together: a verified profile has its record, with a section for
   each callsign, and every record has its profile and is listed.
5. **The G90 is the first record.** `verified_by = ["SV1TEU"]`, with the results of 2026-12-08 and
   2026-12-09 recorded per PTT method in `docs/radios/xiegu-g90.md`.
6. **The procedure is for verifying a model, once.** An operator with a verified radio runs the
   wizard and, if they choose, its 2 s PTT test, which checks their own cable and interface; not
   the procedure.
