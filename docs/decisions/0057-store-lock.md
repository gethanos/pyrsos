<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0057 One store, one caller at a time

- Task: with T5.6 (corrects 0054 point 1)
- Status: accepted
- Wire impact: none

## Context

Decision 0054 relied on every caller of the store running on one event loop. The WebSocket
stream of T5.6 broke that assumption in CI: two streams authenticating at once, each on its own
thread under the test client, used the one SQLite connection at the same moment, and SQLite
refused with "bad parameter or other API misuse". A production gateway runs one loop, but the
store should not depend on how it is called.

## Decisions

1. **Every store method runs under the store's lock** (a re-entrant lock), so the connection is
   never used by two threads at once and a transaction's statements always run together.
2. **Evidence.** Twelve threads each store 400 messages, look up a client, read the inbox and
   record Session ID halves at the same time: without the lock this fails on every run; with it,
   every row is there and nothing fails. The WebSocket tests pass repeatedly.
