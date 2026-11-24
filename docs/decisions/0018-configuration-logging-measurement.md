<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0018 Configuration, logging and measurement practices

- Task: with T2.2
- Status: accepted
- Wire impact: none

## Context

Practices for the gateway and for measurement, adopted after reviewing the
open HF modem Mercury (github.com/Rhizomatica/mercury).

## Decisions

1. **Refuse a partial configuration.** A station file that cannot be read in
   full stops the gateway before it opens any radio or audio device (T5.4).
2. **Diagnosable logs.** The first line names the version and git commit;
   timestamps in UTC; optional JSON Lines; size-capped rotation; a persistent
   fault logged once, with its duration when it clears (T5.4).
3. **Renumbered devices.** Where the platform can renumber a device, the
   station file keeps its name beside its identifier, and the name is used only
   when exactly one device has it (Guide 4.1).
4. **Measurement.** A bench is trusted only after it reproduces published
   figures; adapters for modems with a deterministic test backend run in CI on
   it; negative results are kept in decision notes (M7 onward).
5. **Release notes** state on-air compatibility, from the first release (M5).
6. **Idea for later.** A compatibility layer for existing HF applications built
   for a VARA-style TNC interface. That interface is a byte stream and Pyrsos
   carries records, so it needs its own design.
