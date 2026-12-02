<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0082 The demo's message UIDs come from the secure generator

- Task: after 0.1.0 (reported from use)
- Status: accepted
- Wire impact: none

## Context

The demo drew message UIDs from a generator seeded with `--seed` (default 1), for reproducible
runs. Its stores outlive a run, so a second run drew the same UIDs again: its first message got
the UID of the earlier run's first message, the store refused the duplicate, and sending failed
with a 500. Only demos reopening their stores were affected; `--fresh` and the tests were not.

## Decisions

1. **UIDs come from the secure generator,** as spec 10.2 requires; the seed governs only the
   simulated link.
2. **Evidence.** A test builds the demo twice on the same stores with the same seed and sends a
   message each time; it fails on the code before. Reproduced and confirmed by hand: three runs
   on the same stores, every send accepted.
