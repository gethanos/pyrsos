<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0080 Session ID halves without a store

- Task: after 0.1.0 (external review, finding 55)
- Status: accepted
- Wire impact: none; spec 4.2 already required it
- Refines: 0050, 0053

## Decisions

1. **No store means no sessions for the horizon.** Spec 4.2: a station that cannot keep the
   halves it used across restarts must not open or accept sessions until the stale-frame horizon
   has passed since it started. The half history did this when a store failed to load (0050), but
   a history built with no store at all, as the runtime's default was, skipped it. Now any
   history without a store blocks sessions for the horizon, opened or accepted alike.
2. **Only a station with no earlier life may skip it.** A simulated station without a store has
   never run before, and its history in memory covers its whole life; it says so explicitly
   (`first_run`). A simulated station given a store is treated as a gateway that may have run
   before, and the store decides, as in the restart scenarios. The real gateway always has a
   store.
3. **Evidence.** A runtime built without a history refuses to open a session; a responder whose
   history has no store refuses an incoming request, which ends closed at the caller; a first-run
   history is not blocked. The test fails on the code before. The job-outcome test of 0079 also
   covers both orders of a watchdog cut and the burst completing, as the reviewer asked.
