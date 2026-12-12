<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0092 The web interface in CI

- Task: after the first public release (web interface tests in CI)
- Status: accepted
- Wire impact: none

## Context

The web interface's JavaScript (decision 0059) was tested in a real browser only where
Playwright happened to be installed: `tests/e2e` skipped everywhere else, CI included. Its
message paging (decision 0081), a walk over pages of the inbox and the outbox, had no test at
all.

## Decisions

1. **A CI gate runs the browser tests.** Gate 12 installs Playwright from the `browser`
   dependency group, locked in `uv.lock` like every other dependency, installs Chromium with it,
   and runs `tests/e2e` against the demo. `PYRSOS_REQUIRE_BROWSER` makes a missing Playwright
   fail the gate instead of skipping it; elsewhere the tests skip without it, and when its browser
   cannot be launched.
   `PYRSOS_BROWSER_CHANNEL=chrome` runs them with an installed Chrome.
2. **The paging is tested as the interface uses it.** The browser asks the real API for pages of
   two messages, so that the inbox and the outbox each span several pages, and the test checks
   that a fresh page shows every message once, the outbox in the order it was written, after
   walking both lists.
3. **What the test found is fixed in the interface.**
   - Text typed while a message was still on its way to the gateway was erased when the send
     finished. Only the message just sent is now cleared.
   - Loads overlap: a walk over several pages, or an event's reload beside a send's, could answer
     after a later one and show the older state, such as a delivered message still queued, until
     something loaded again. Each kind of load (stations, sessions, messages) now counts the
     loads it starts, and only the latest started is shown.
