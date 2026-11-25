<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0030 A frame is sent when the adapter completes it

- Task: with T3.7
- Status: accepted
- Wire impact: none

## Decisions

1. **Rule.** A transmission is not complete because the runtime requested it or
   because the adapter accepted it; it is complete only when the adapter reports
   the job completed. `StationRuntime.transmitted(ok=True)` means exactly that:
   the frame was transmitted locally. It says nothing about reception, which
   only the peer's answers confirm (RECORD_ACK in M4).
2. **Fix.** The runtime used to tell the machines `FrameSent` and `CallsignSent`
   when it handed a frame to the radio. It now tells them only when the burst
   ends with the job completed. A burst that failed, was cancelled or was cut
   short tells no machine, so a failed burst never restarts the keepalive idle
   time or the identification interval.
3. **Accounting stays with the controller.** Duty-cycle time is what the
   transmit controller measured between keying and unkeying, failed bursts
   included (spec 13.3).
