<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0003 Core interfaces, constants and registry enums

- Task: T1.1
- Status: accepted
- Wire impact: none

## Context

T1.1 puts the Guide 6 signatures into `src/pyrsos/` unchanged and adds the wire
constants and registry enums. Doing so raised placement and tooling questions,
and the cross-checks against the specification found one wrong reference.

## Decisions

1. **Placement.** Each Guide 6 block lives in an `interface.py` of its package
   (or the module the guide names: `transport/api.py`, `transport/acktimer.py`,
   `codec/clock.py`), and each package re-exports its public names. Guide 6
   lists the files.
2. **Constants and registries.** Wire numbers are `Final` constants in
   `codec/constants.py`; every spec registry with numeric codes is an `IntEnum`
   (or `IntFlag` for capability bits) in `codec/registry.py`, named after the
   spec's words. Simulation timer defaults (spec 9.4) are not wire constants and
   arrive with the machines that use them (M3, M4). Pyrsos-IM types and reasons
   arrive with the profile in `apps/im` (T5.1), because applications may not
   import `codec`.
3. **Tests against the text.** `tests/unit/codec/test_registry_enums.py` parses
   the spec tables and enumerations (5.5 to 5.9, 6.1, 6.5, 7.1, 7.4, 8.3, 8.5,
   12.2, 4.3 and quoted limits) and compares them with the enums and constants,
   including that every word of a member name appears in the spec's meaning.
4. **`ProfileRef` for applications.** `transport/api.py` re-exports it, because
   the import contract forbids `apps` from importing `link_api` while
   `Transport.connect` takes `ProfileRef`.
5. **`DecodeError` text.** Guide 5.2 described `DecodeError(rule, reason)` with
   a `DecodeReason` type; Guide 6.2, the code contract, has
   `DecodeError(rule, action, error_code)`. Section 6 wins and 5.2 now matches.
6. **Type aliases stay `TypeAlias`.** Ruff's UP040 would turn them into PEP 695
   `type` statements, which cannot be used with `isinstance()`. The rule is
   disabled with a comment in `pyproject.toml`.
7. **Coverage of contracts.** `Protocol` classes and `...` bodies are excluded
   from coverage; they have no executable code.
8. **Spec 1.0 rev 4, editorial.** The 5.5 frame-type table sent DATAGRAM to
   section 7.7 (flow control); it is defined in 7.8. A new test checks that every
   5.5 row points at a section that names the frame type.
