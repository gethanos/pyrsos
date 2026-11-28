<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0058 Event stream runs; a time limit for every test

- Task: with T5.7 (corrects 0056 point 6)
- Status: accepted
- Wire impact: none

## Context

Event sequence numbers live in memory and start again at 1 when the gateway starts. A browser
that had seen event 500 and reconnected to a restarted gateway with `since: 500` got an empty
replay and then only new events: it missed everything that changed across the restart, with no
`resync` to tell it so.

## Decisions

1. **Each run of the gateway has a random identifier,** sent in the stream's `hello`
   (`{"type": "hello", "run": ..., "seq": ..., "role": ...}`).
2. **Resuming needs the run.** The first message is `{"token", "run", "since"}`. If `run` is
   missing or is another run, or `since` is ahead of this run's numbering, the client gets
   `resync` and reloads state from the REST API. `since` is exclusive: the client gets events
   numbered after it, never `since` itself.
3. **Nothing before authentication.** A connection is subscribed only after the token in its
   first message is valid; until then it receives nothing, and after 10 s it is closed with 4401.
4. **Every test has a time limit** (pytest-timeout, 120 s). A test that waits for something that
   never comes fails by name instead of holding CI until GitHub's six-hour limit.
5. **Evidence.** A resume within a run returns exactly the events after `since`; a resume with an
   old run's identifier, with none, or with a `since` from before a restart gets `resync`; a
   connection that never authenticates receives only the close, and no subscription exists for
   it.
