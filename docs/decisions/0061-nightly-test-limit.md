<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0061 The nightly run's time limit per test

- Task: with T5.7 (follows 0058)
- Status: accepted
- Wire impact: none

## Context

Decision 0058 gave every test a 120 s limit, so a test that hangs fails by name. The nightly
workflow runs the same tests at full strength: 100,000 cases per decoder and 2,000 seeds per
scenario, each test taking many minutes by design. The first nightly run after 0058 stopped the
fuzzing and the session scenarios at 120 s, although nothing had hung.

## Decisions

1. **The nightly steps run with a 2-hour limit per test** (`--timeout=7200`). A test that really
   hangs is still stopped and named, within the job's own 4-hour limit; CI on pull requests keeps
   120 s.
