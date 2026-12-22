<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0109 M6 closes with two parts of its gate not met

- Task: T6.7
- Status: accepted
- Wire impact: none

## Context

The gate of M6 is stated in spec 15.2, Guide 8 and decision 0106. Measured in
`docs/reports/m6-performance.md`:

| Part of the gate | Result |
| --- | --- |
| Q01 to Q05 pass; the report compares runs with and without QSY; the catalogue claims `qsy` | Met |
| Correctness on every run (0106 point 1) | Met |
| QSY effectiveness (0106 point 3) | Met |
| Glare resolved (spec 15.2) | Met |
| Reliability (0106 point 2) | **Not met:** 98.3% of records accepted, 84.7% of runs with 99% of their records accepted, 96.2% of runs with every pair connected in 10 minutes; the target is 99% for each |
| Beacon occupancy within its target (spec 15.2) | **Not met at every station:** 4.7% on average without QSY and 2.4% with it, against 5%, but above 5% at 34% and 2% of stations |

The losses were followed record by record, as 0106 point 4 asks. With QSY, all but one of the
2,018 records not accepted belong to pairs that did not move and stayed together on the discovery
frequency. No loss was traced to a correctness fault. Asking those pairs to move again raises
delivery without a change to the protocol.

## Decisions

1. **M6 closes with these two parts not met.** This is an exception to the rule of Guide 8 that a
   gate is green before the next milestone starts. The reason: correctness holds, the cause of the
   shortfall is known, and the remaining questions need either the first real modem or a decision
   on what applications do, not more tuning against the simulator.
2. **The targets stay.** Decision 0106 and the gate of spec 15.2 are not changed to fit the
   results. Both parts are measured again with the first real link profile.
3. **Nothing is added to the protocol.** Moves are not repeated automatically, the beacon
   interval keeps its formula, and decision 0107 keeps its status until it is measured with a real
   modem.
4. **The open issues of the report are inputs to M7.**
5. **The catalogue claims `qsy`** and the conformance gate enforces M6. QSY stays off on the air
   until the review of M8 clears it (spec 12).
6. **Revision 13 of the specification** states which candidates a station can reach without a
   tuning carrier (decision 0100) and how sessions share the station's radio during and after a
   QSY (decision 0101 points 16 and 19, decision 0104 point 1).
