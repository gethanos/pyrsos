<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0042 A cancelled record's queued frames are withdrawn

- Task: with T4.7
- Status: accepted
- Wire impact: none

## Decisions

1. **Withdraw.** When a record is cancelled or expires after some of its parts were
   handed out, the sender asks the runtime to withdraw that record's frames still
   waiting in the transmit queue (`WithdrawQueued`) before it queues the
   RECORD_CANCEL. Frames already on the air are not affected.
2. **Why.** The receiver ends the record REJECTED 0x05 either way, so the frames
   only cost airtime, and the half-duplex channel has none to spare.
3. **One ending per record.** The tests that race a record's endings against each
   other are grouped under that invariant: channel close against ACCEPTED, cancel
   against the application's answer, a repeated RECORD_CANCEL (answered the same,
   the application told once), and the application's answer against its timeout
   in both orders.
