<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0053 Restart-conservative monotonic quarantine of Session ID halves

- Task: with T5.5 (corrects 0052 points 6 and 7)
- Status: accepted
- Wire impact: none

## Context

Decision 0052 aged stored Session ID halves by the wall clock unless the clock was more than
the horizon ahead of the newest stored half, and pruned halves by comparing stored times. A
forward jump smaller than the horizon went undetected: a half used 30 minutes before a
restart, read with a clock 23 hours fast, looked 23.5 hours old and was released after 30
minutes; halves stored before and after such a jump could be pruned early. No check on the
stored times can tell a small jump from ordinary elapsed time.

## Decisions

1. **The quarantine is a runtime safety interval,** measured only on the monotonic clock of a
   running gateway. Invariant: a stored half is unavailable for reuse until it has spent the
   whole horizon (24 h) in a running gateway after being loaded into it.
2. **Every load gives every stored half a fresh deadline,** now plus the horizon. The deadline
   is runtime state and is never stored; a restart before it passes starts the horizon again,
   so it can be reset but never shortened.
3. **A half leaves the store only when its deadline passes in a running gateway.** If the store
   cannot delete it, the half stays stored and is reserved again at the next start, which is
   only conservative.
4. **The stored UTC time is diagnostic only.** It is written for logs and never read for
   loading, expiry, deletion or reuse. No clock error, jump in either direction, while stopped
   or while running, or absence of a clock, can release a half early.
5. **The cost** is that halves used shortly before a shutdown stay reserved for another
   horizon after the next start: a few dozen of 65,535 per peer.
6. **Evidence.** The exact case above; stored times from the far past to the far future, and
   none, against clocks behind, ahead and absent, all giving a full horizon from the load;
   clock jumps while running changing no deadline; three restarts each 23 h in, then a full
   day of running time before release; a store that cannot delete keeping the half reserved.
