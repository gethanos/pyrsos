<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0004 Rename HFNET to Pyrsos

- Task: none (project decision, 2026-11-18)
- Status: accepted
- Wire impact: none

## Context

"HFNET" collides in search with other projects (an HF planning tool, a
computer-vision network, a 1980s propagation program). Alternatives were
checked for conflicts: Janus is a NATO underwater communications protocol
(STANAG 4748) and a widely used WebRTC gateway; Hermes and Mercury are
Rhizomatica's open HF data system and modem; Metadosis is a Greek telecom
company. No software or radio project named Pyrsos was found.

## Decision

The project, protocol and reference implementation are named **Pyrsos**
(πυρσός, signal torch: the fire beacons ancient Greeks used to relay messages
over long distances). Renamed with it:

- Python package `hfnet` to `pyrsos`; repository `gethanos/hfnet` to `gethanos/pyrsos`.
- Documents to `docs/spec/pyrsos-spec-v1.0.md` and `docs/guide/pyrsos-guide-v1.0.md`;
  the specification becomes v1.0 rev 5 and records the former working name.
- Profile names HFNET-IM and HFNET-SIM to Pyrsos-IM and Pyrsos-SIM; enum
  members `PYRSOS_IM` and `PYRSOS_SIM`. Profile IDs and versions are unchanged.
- Vector file to `vectors/pyrsos-v1-vectors.json`. Only descriptive strings
  changed; every `frame_hex` and expected result is byte-identical.
- Capture files from `.hfcap` to `.pyrcap`; the Rust crate (T0.4) will be `pyrsos-codec`.

Nothing on the wire carries the name, so no frame, vector or procedure changes.
Earlier decision notes are updated to the new names; their content is unchanged.
