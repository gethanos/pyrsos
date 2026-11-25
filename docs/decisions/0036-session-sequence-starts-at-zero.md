<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0036 Session sequence spaces start at 0

- Task: with T4.2
- Status: accepted (corrects 0029 point 5)
- Wire impact: none

## Decisions

1. **Spec 4.4.** The discovery space of a station starts at a random value; each
   session's space starts at 0 in each direction. The runtime had started
   session spaces at random values too. A receiver accepts any first number, so
   stations interoperated, but the behaviour did not follow the normative
   table, and an implementation following the spec would differ from ours.
2. **Fix.** A session's sequence space now starts at 0. A new session with the
   same peer starts at 0 again: its new Session ID separates it from the old
   one, so the numbers never meet.
3. **Test.** Both directions of a session start at 0, and so do both directions
   of a second session with the same peer after the first one closed.
