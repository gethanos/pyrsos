# Contributing to HFNET

## Sign-off (DCO)
Every commit must carry a `Signed-off-by:` line (`git commit -s`), certifying
the Developer Certificate of Origin 1.1 (https://developercertificate.org/).
There is no CLA: copyright stays with each contributor, so the code can never
be relicensed as closed source by anyone.

## What goes where
- Changes visible on the air (frames, procedures, registries) need an HFNET
  Enhancement Proposal (HEP) in `docs/heps/` with rationale, wire impact and
  new vectors in `vectors/generate_vectors.py`.
- Implementation-only changes are normal pull requests.
- Decisions taken while coding go in `docs/decisions/NNNN-title.md`.

## Workflow
Work follows the task IDs in the Implementation Guide, section 8.
A pull request is mergeable when every CI gate (Guide 7.4) is green.

## Style
Conventional Commits (`feat(codec): ...`), `ruff`, `mypy --strict`,
SPDX header in every file, spec section references next to every rule.
