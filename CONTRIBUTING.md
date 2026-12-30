<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Contributing to Pyrsos

## Sign-off (DCO)
Every commit must carry a `Signed-off-by:` line (`git commit -s`), certifying
the Developer Certificate of Origin 1.1 (https://developercertificate.org/).
There is no CLA. Contributors keep the copyright in their contributions, so
the project cannot relicense them under different terms on its own.
Contributing does not confer ownership of the project or authority over its
decisions (`PROTOCOL-PLEDGE.md`, point 5).

## What goes where
- Changes visible on the air (frames, procedures, registries) start as an
  enhancement proposal in `docs/proposals/`: copy the template, describe the
  motivation, the wire impact and the new vectors in
  `vectors/generate_vectors.py` (see `docs/proposals/README.md`).
- Implementation-only changes are normal pull requests.
- Decisions taken while coding go in `docs/decisions/NNNN-title.md`. Decision
  notes are a record: a later change adds a correction marker, it never
  rewrites the note.
- Security problems are reported privately (`SECURITY.md`), not in issues.

## Workflow
Work follows the task IDs in the Implementation Guide, section 8.
A pull request is mergeable when every CI gate (Guide 7.4) is green.

## Running the CI gates locally
The workflow `.github/workflows/ci.yml` runs the gates of Guide 7.4. The same
checks, from the repository root:

```sh
uv sync
uv run ruff check . && uv run ruff format --check .        # 1
uv run mypy --strict src/ tools/                           # 2
uv run lint-imports                                        # 3
uv run --no-project python vectors/generate_vectors.py \
  && uv run --no-project python vectors/generate_datac_vectors.py \
  && git diff --exit-code -- vectors/                      # 4
uv run pytest --cov --cov-report=json:coverage.json \
  --conformance-report=conformance-report.json             # 5
uv run python tools/ci/check_coverage.py coverage.json     # 6
uv run python tools/ci/check_conformance.py \
  --report conformance-report.json                         # 7
python3 tools/ci/check_dco.py origin/main..HEAD            # 8
```

A test that proves a conformance catalogue ID carries
`@pytest.mark.conformance("C01")`; the catalogue is
`tests/conformance/catalogue.toml` (see `docs/decisions/0001-ci-gates.md`).

## Specification revisions
A revision is cut only at a release. Between releases `main` carries one working
revision, marked `(draft, unreleased)` in the specification's header and `draft` in
its history row, and every change goes into it. At a release the marker comes off
and the date goes in; the next change opens the next revision as a draft
(decision 0078).

## Changes on the air
`docs/registry/on-the-air.toml` names the oldest release that `main` talks with. If a station
with the last release and one with your change would not understand each other, set `talks_with`
there to the next version. Such a change goes out in a release, never in a nightly build alone
(decision 0167).

## Style
Conventional Commits (`feat(codec): ...`), `ruff`, `mypy --strict`,
SPDX header in every file, spec section references next to every rule.
