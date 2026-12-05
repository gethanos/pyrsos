<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0002 Specification and guide live in the repository

- Task: T0.3
- Status: accepted
- Wire impact: none

## Context

The specification and the Implementation Guide were drafted as online documents.
T0.3 exports both to Markdown. From now on two copies would exist, so one must
be authoritative, and the machine-readable files that repeat spec values
(registries, conformance catalogue) need a way to stay in step with the text.

## Decisions

1. **The repository copies are authoritative.**
   `docs/spec/pyrsos-spec-v1.0.md` and `docs/guide/pyrsos-guide-v1.0.md` are the
   documents; the drafts they were exported from are historical and are not
   edited again. Specification changes go through pull requests (with a HEP
   when they are visible on the air, spec 15.3); guide changes are normal pull
   requests (Guide 1).
2. **One file per specification version.** A revision edits the same file and
   adds a row to spec 16.4; git keeps every earlier text. A new version
   (v1.1, v2.0) gets a new file. The guide layout (Guide 5) says so.
3. **Revision 3 is editorial.** The first repository edition is v1.0 rev 3:
   - 15.2 moves A05 from the M1 to the M3 gate (decision 0001);
   - 15.3 named the open-implementation rule for "interoperable registry IDs
     `0x0001`-`0x7FFF`", while 5.8 splits that range into interoperable
     (`0x0001`-`0x00FF`) and registered (`0x0100`-`0x7FFF`). The rule now names
     both classes, which is what the stated range already covered. No ID,
     frame or procedure changes, and the vectors are unchanged.
4. **Registry files carry the registered values.** `link-profiles.toml` holds
   the Appendix A parameters of Pyrsos-SIM (MTU, discovery maximum, burst
   limits, anti-replay window, link ARQ, soft combining, robust mode, modes)
   following the 11.8 registration checklist, so code can load them (T1.1, T2.3).
5. **Tests tie the copies to the text.** `tests/unit/test_spec_documents.py`
   parses the specification's tables and fails when a registry entry, its range
   class (5.8) or the conformance catalogue (14.4, 15.2) disagrees with them.
