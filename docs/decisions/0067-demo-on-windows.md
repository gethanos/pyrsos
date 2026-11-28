<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0067 The demo works on Windows

- Task: R1 (release preparation)
- Status: accepted
- Wire impact: none

## Decisions

1. **Testers use what they have,** so the simulation demo is supported on Linux and Windows
   from the first release, both checked in CI; macOS is expected to work but is not checked. The gateway on a real radio still targets Linux first
   (Guide 2); nothing in the documents claims Windows radio support.
2. **CI gate 11** runs on Linux and Windows: the demo's and the gateway's tests, then
   `tools/ci/demo_smoke.py`, which starts the real demo with fresh stores and uses it as a
   browser would: both pages load, both event streams authenticate, DEMO1 opens a session to
   DEMO2, a message is Delivered at DEMO1, stored once in DEMO2's inbox with its exact text,
   and announced on DEMO2's stream. It uses only the standard library and the gateway extra.
3. **No test is skipped or weakened for Windows.** A Windows failure is fixed, or, if it is a
   genuine platform limit, documented before the release.
4. **The README** gives the Windows install of uv; the three commands are the same.
