<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0096 Operator recovery of the transmit inhibit

- Task: gateway, after T5.8: operator recovery of the transmit inhibit
- Status: accepted
- Wire impact: none

## Context

The transmit controller (0088) has one fault path, `_drop`: it latches the inhibit with a
reason, ends any grant with its key-down time counted, and releases PTT by the most direct path
the radio offers. The inhibit holds until `recovered()`, with no grant and nothing in flight,
finds the radio healthy and PTT read back released (settle, then a confirmation window, 0088),
with no fault taking the fault path while that readback ran.

Who calls `recovered()` depends on the reason:

- **Lifted by the gateway:** `radio_fault`, `radio_check`, `ptt_unverified` and `tune_overrun`
  (`HEALTH_INHIBITS`, 0089, 0090). The connection manager calls `recovered()` once the radio
  answers again.
- **Not lifted at all today:** `ptt_stuck`, set when a readback after unkeying, or a recovery
  readback, finds PTT keyed, or at start-up (spec 13.3); and `emergency_stop`, set through the
  controller's `emergency_stop()`. Only a restart clears them, through start-up's PTT check,
  which leaves no record that anyone decided to.

Two further facts from the code:

1. **The latch keeps only the latest reason.** `_drop` replaces the reason each time. An
   `emergency_stop` or a `ptt_stuck` followed by a radio fault becomes `radio_fault`, and the
   connection manager then lifts it as soon as the radio answers and PTT reads back released:
   an inhibit meant for the operator is lifted without one.
2. **Nothing outside the controller called `emergency_stop()`.** No API or page reached it.

## Decisions

1. **Two kinds of inhibit.** `radio_fault`, `radio_check`, `ptt_unverified` and `tune_overrun`
   are lifted by the gateway as now *(added since in 0180: `radio_absent` too)*. `ptt_stuck` and `emergency_stop` are held for the operator:
   only the operator's recovery lifts them, never the connection manager.
2. **A held inhibit is not replaced.** A fault taking the fault path while a held inhibit is
   latched does everything the fault path does (grant ended, duty cycle counted, PTT released)
   and is logged and published, but the latched reason stays the held one. Between the two held
   reasons, `emergency_stop` stays once set; `ptt_stuck` gives way to it. This goes into the
   controller's written lifecycle first.
3. **The command.** `POST /api/v1/radio/recover`, operator role only; a viewer or a user is
   refused with 403, as for the tune (0090). It takes no body. It recovers any inhibit, held or
   not, with the same verification, so the operator does not need to know which kind it is.
4. **What it does, in order,** in the controller (`recover()`), the only place that lifts a held
   inhibit:
   1. Refused, with the inhibit unchanged, when nothing is inhibited (409 `not_inhibited`), when
      a grant holds the radio or a radio operation is in flight, including another recovery
      (409 `radio_busy`), or when the radio is not healthy (409 `radio_unhealthy`).
   2. PTT is released again by the most direct path, as the fault path does: the operator may
      recover after correcting a cause, and the release is not assumed to have taken.
   3. PTT is read back as `recovered()` reads it: settle, confirmation window, and no fault
      during the readback.
   4. Released: the inhibit is lifted; answer 200 `{"transmit": "ok", "cleared": REASON}`.
      Read keyed: the fault path again as `ptt_stuck` (held); answer 409 `ptt_stuck`. After a
      tune past its limit, read keyed: `tune_overrun` stays, since the radio may still be
      finishing its tune (0090) and the inhibit holds while PTT reads keyed; answer 409
      `tune_in_progress`. Readback
      failed or timed out, or a fault during it: the inhibit stays, a held one with its reason,
      any other as `ptt_unverified`, as after any failed readback; answer 409 `ptt_unverified`.
5. **No transmission during recovery.** The inhibit stays latched until the readback has
   passed, so every request is refused meanwhile by the existing first check; the readback
   counts as a radio operation in flight, so a second recovery, a tune or a PTT test is refused
   with `radio_busy`.
6. **Why a verified release is enough for `emergency_stop`.** An emergency stop does only what
   the fault path does: it latches the inhibit, ends the grant and releases PTT. It changes no
   other state: sessions, messages, the duty cycle's record and the station file stay as they
   were, and the radio's own settings are not touched. So the conditions for transmitting again
   are the same as after any fault: a healthy radio, PTT read back released, and here, the
   operator's decision, which the command is.
7. **Record.** Every recovery, lifted or refused, is logged with the operator's token name, the
   reason it cleared or the refusal, and published as an event: `radio.inhibit_cleared`
   `{reason, by}`, or `radio.recovery_refused` `{reason, refusal, by}`. A held inhibit that
   kept its reason over a later fault (point 2) is logged with both reasons.
8. **The stop.** `POST /api/v1/radio/stop`, for the user and operator roles, since stopping a
   transmission is never unsafe, calls the controller's emergency stop: the fault path, held as
   `emergency_stop`. It is published as `radio.stopped` `{by}` and logged.
9. **The page.** On a station with a real radio, a Stop button in the header for a user or an
   operator. Status shows the inhibit's reason; for an operator, a Recover button beside it,
   with the answer shown in Status. The terminal has no stop or recovery command: the API and
   the page are the operator's. The demo, on the simulator, offers neither (409 `no_radio`).
10. **Start-up.** A `ptt_stuck` found by start-up's PTT check is held like any other and
   recovered the same way, without a restart.
11. **The radio back under a held inhibit.** The radio's fault, in the log and the events,
    clears only once PTT is verified released, which under a held inhibit is the operator's
    recovery. So that the operator knows the radio answers again, the log says it once:
    "the radio answers again; transmission stays inhibited (REASON) until an operator
    recovers it".

## Evidence

- Controller tests: a held inhibit keeps its reason over a later radio fault, and
  `emergency_stop` over `ptt_stuck`, and the gateway's own recovery leaves it; the operator's
  recovery refused when not inhibited or unhealthy, and a second one while one runs, with a
  request refused meanwhile; lifting after a release read back; a release that does not take
  read keyed as `ptt_stuck`; a fault during the readback keeps the held inhibit. On Hamlib's
  real `rigctld` against an emulated radio, a stuck PTT recovered only by the operator.
- API tests: the roles, the answers and the events in order, with who made each.
- A browser test on the gateway's own process against the emulated radio: Stop, then Recover
  in Status, back to "Transmit ready".
- On the G90 station of 0086, on 2026-12-16: a stop from the page, then a recovery. A second
  stop, the radio switched off (a radio fault), a recovery refused as `radio_unhealthy`; the
  radio switched on again: the stop stayed held, with no "radio fault cleared" until the
  operator recovered, about three minutes later, which cleared both. The log said nothing in
  between that the radio answered again; the line of point 11 was added for that.

*Changed later: Status opens by itself, with Recover in view, for an operator who presses Stop, and the page says
"Stopped" in place of `emergency_stop` (point 9).*
