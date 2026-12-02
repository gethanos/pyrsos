<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0083 Bounds on message cursors and adapter metrics

- Task: after 0.1.0 (external review of main)
- Status: accepted
- Wire impact: none

## Decisions

1. **Message cursors are bounded above.** `inbox_before` and `outbox_before` take at most
   2^63 − 1, the largest ID SQLite holds; a larger number is a bad request (422), not a 500.
2. **Metrics are validated where the adapter makes them,** as health events and capabilities
   already are: a quality word outside spec 11.6's five classes, a frame error rate outside 0 to 1,
   a negative count or goodput, a non-positive bandwidth, or an SNR, goodput or error rate that
   is NaN or infinite is refused with every problem named.
   The adapter contract and the scheduler each name the five classes (the import rules keep the
   contract from depending on the transport); a test keeps the two lists equal.
3. **Evidence.** Each fix has a test that fails on the code before.
