<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0070 PTT release at start-up when the hardware fails

- Task: after 0.1.0 (found in an external code review)
- Status: accepted
- Wire impact: none
- Corrects: 0052 (step 5)

## Context

Start-up promises that a failure in step 5 (release PTT and verify) or step 6 (the radio
answers) leaves the gateway running, inhibited, with the fault logged. But `release_ptt`
called the release command, the read-back and the direct release without handling
exceptions, and so did the radio check. A serial link failing at that moment made `start`
fail with the exception: the gateway never reached the inhibited state it promises, and
the operator saw a crash instead of the fault.

## Decisions

1. **PTT counts as released only when it reads back released.** Never by default, and
   never because nothing raised.
2. **A failed release command does not stop the release.** If the normal command raises,
   or PTT still reads keyed, the most direct release the radio offers is attempted.
3. **A read-back that fails is "cannot verify", not "released".** The fault is
   `ptt_unverified` when PTT cannot be read at all, `ptt_stuck` when it reads keyed; either
   way transmission stays inhibited and the fault is logged with each failure's cause.
4. **A radio check that raises inhibits transmission** as `radio_check`, like a radio that
   does not answer.
5. **Evidence.** Tests with a radio whose commands and read-backs each raise: a failing
   command still leads to the direct release, every failure ends in a fault and never in
   "released", and start-up survives each case inhibited with the fault logged. The tests
   fail on the old code.
