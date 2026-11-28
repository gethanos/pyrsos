<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0064 Pyrsos-IM: a record cut off by its channel closing is retried

- Task: T5.9 (found by the M5 scenario); spec revision 11
- Status: accepted
- Wire impact: none

## Context

Spec 10.4 made a message Failed on any REJECTED without bit 7. One of those reasons, 0x03, is
given by the transport, at both ends, to records in flight on a channel that closes (7.1): when
an operator closes a session, for instance. The receiving application never judged the message.
In 200 runs of the M5 scenario one such message ended Failed although nobody had refused it.

## Decisions

1. **REJECTED 0x03 makes a Pyrsos-IM message Pending retry,** not Failed. It is sent again with
   the same UID in a later session; the receiver's duplicate store shows it at most once. The
   other reasons without bit 7 (0x01, 0x02, and the application's own) still fail it; 0x05 is the
   transport cancelling the record at the message's expiry, which fails it as expired.
2. **Specification revision 11** says so in 10.4. It changes what a sender does locally, not a
   byte on the air.
