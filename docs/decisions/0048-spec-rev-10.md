<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0048 Specification revision 10

- Task: release preparation, after T0.4
- Status: accepted
- Wire impact: none; no byte on the air changes

## Decisions

1. **The freeze.** Section 1 now states that the wire format of sections 4 to 8, 10
   and Appendix A is a public interoperability freeze (decision 0047), and that any
   change visible on the air needs a new wire version through the HEP process.
2. **Clarifications, by kind.** Each one states behaviour the reference
   implementation already has and that an independent implementation needs to
   match; none adds a field, a value or a frame.
   - From the second codec (0047): ERROR 0x0003 only for an otherwise valid record
     frame, a DATAGRAM on channel 0 or 255 discarded, and a refused channel
     carrying no parameters (6.4, 7.1, 7.8, 8.6).
   - From the record layer: the record-ID window for records arriving out of order
     (7.2, 0037); incomplete-record slots, admission, and dropping without
     rejecting (7.3, 0040); when a change counts as reported and what a LINK_PROBE
     is answered with, including the status-retention period (7.4, 0038); retry
     limits per fragment with local failures counted apart, and the ACK wait
     (7.6, 0035, 0045); cancel withdrawing queued frames and remembering unseen
     records (7.6, 0041, 0042); credit as a snapshot, its computation and its
     scope (7.7, 0040); a datagram can be lost (7.8).
   - From the session layer: the adapter's channel assessment (3.5, 0031);
     Session ID halves kept across restarts (4.2, 0031); channel access cannot
     prevent collisions (6.2) and the S07 outcome (14.4, 0046); channel-number
     quarantine (7.1, 0026); local cancel of an unanswered request (9.1, 0046);
     the delay assumption of invariant 1 (14.3).
   - From rate control: a lost RATE_CONFIRM (A.5, 0045).
3. **A known gap.** 4.2 now requires the Session ID half history to survive a
   restart. The reference implementation keeps it in memory; persistence comes
   with the gateway store (T5.2). *Closed in 0050.*
