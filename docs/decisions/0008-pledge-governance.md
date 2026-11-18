<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0008 Pledge: no patent promise, maintainer decides

- Task: none (governance, 2026-11-18)
- Status: accepted
- Wire impact: none; specification rev 7 (15.3)

## Context

Pledge point 2 promised, for every contributor, not to assert patents. No
contributor ever agreed to it, so it claimed a commitment nobody had made.
The project does not intend to grant patent assurance; a standard patent
agreement (OWFa) was considered and rejected for that reason. Separately,
neither the pledge nor spec 15.3 said who decides on HEPs, registry IDs and
the name, which are what keeps control of the project's identity and
direction.

## Decisions

1. Pledge point 2 is removed; spec 15.3 no longer mentions it.
2. The project maintainer, currently SV1TEU, has final authority over
   enhancement proposals, interoperable and registered ID assignments and use
   of the Pyrsos names (pledge point 5, spec 15.3). The role is named rather
   than the person, so a deliberate succession needs no rewrite.
   Contributions, participation and review confer no ownership or authority.
3. The pledge says it grants no patent rights and no warranty against
   patent claims.
4. Relicensing stated precisely: without a CLA the project cannot relicense
   contributions on its own; contributors themselves still can. The earlier
   "never by anyone" was an overclaim.
5. The repository opens after T0.4 (Guide 1.1), matching the roadmap.

## Limits, for the record

The licences do not stop an independent closed implementation of the
protocol; they keep the reference code and derived specifications open. The
name and registry rules are project policy. Publishing the specification
makes what it discloses public prior art; it does not prevent patents on
later additions or on details it does not describe.
