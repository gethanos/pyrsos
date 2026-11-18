<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0001 CI gates and conformance milestones

- Task: T0.2
- Status: accepted
- Wire impact: none

## Context

Guide 7.4 lists eight gates for every pull request. Before any code exists most
of them have nothing to check, but they must already be real checks so that the
first codec patch is held to them. Writing the gates surfaced three questions
the guide and the specification do not answer exactly.

## Decisions

1. **Gate 7 reads a machine-readable catalogue.** `tests/conformance/catalogue.toml`
   copies spec 14.4 (66 IDs) and gives each ID the first milestone whose gate
   requires it. `enforced_milestone` starts at `M0` and is raised by the task
   that closes a milestone's gate (T1.8 sets `M1`, T2.6 `M2`, and so on). The
   gate fails when a test names an ID the catalogue lacks, when two tests claim
   one ID, or when an ID required at the enforced milestone has no passing test.
   Tests for later milestones may land early; they only have to pass.
2. **Milestone of each ID.** Spec 15.2 and Guide 8 differ in two places; the
   catalogue follows the task plan, because milestones are not observable on
   the air (Guide 1) and the task plan says where the code is written:
   - A05 (delayed frame from an earlier session) needs Session ID lookup in the
     transport, so it is required at M3 (T3.6), not M1. Spec 15.2 is updated to
     match: M1 gate "A01 to A04", M3 gate "S, H, L tests and A05".
   - K04 is required at M4 on Pyrsos-SIM (T4.9) and is run again on the first
     real profile at M7, as spec 15.2 already says. K05 is required at M7.
   - Q01 to Q05 are required only when `claimed_extensions` contains `qsy`.
3. **Layer packages exist from the start.** Empty `codec`, `state`, `transport`,
   `link_api`, `adapters`, `apps`, `gateway` and `sim` packages make the layer
   contract check real modules instead of skipping missing ones. Two forbidden
   contracts add the Guide 5 rules a layer list cannot express: adapters import
   only `link_api`, applications use only the transport API.
4. **Coverage counts statements and branches together** (coverage.py branch
   mode). A package with nothing measurable passes trivially.
5. **DCO gate.** Every non-merge commit needs at least one well-formed
   `Signed-off-by: Name <email>` line. The signer need not be the author: a
   maintainer who applies a patch series with `git am -s` certifies it under
   DCO clause (b) or (c). Merge commits made by GitHub are skipped.
6. **One required check.** The job `CI gates` succeeds only when all gate jobs
   succeed, so branch protection names one check that never changes as jobs are
   added. Actions are pinned to commit SHAs and uv to an exact version.

## Not in this task

Nightly simulation (2000 seeds) and long fuzzing campaigns arrive with T2.5 and
T1.8; the 50-seed simulation runs join gate 5 when the simulator exists; the Rust
codec job arrives with T0.4.
