<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0106 M6 acceptance criteria

- Task: T6.6, T6.7
- Status: accepted
- Wire impact: none

## Context

Scenarios that pass their checks do not show by themselves that stations can depend on the
protocol. M6 is judged by criteria set before the many-station scenario of decision 0105 is
measured, so that the results cannot move them. The six metrics of the T6.7 report are the
measurements behind these criteria, not further rules.

## Decisions

1. **Correctness, on every run in both modes.** Each record a station started has exactly one
   outcome for its sender. A record reported ACCEPTED reached the receiving application exactly
   once (spec 14.3 invariant 3). No record reaches an application twice, and none reaches one
   that no station started. No record is acknowledged after its session closed (invariant 7).
   A single run that breaks one of these is a correctness failure, whatever its delivery.
2. **Reliability, over the nightly seeds, in both modes.** In at least 99% of runs every pair is
   connected within 10 minutes of its first call. At least 99% of submitted records are
   accepted before the close, both over all runs together and in at least 99% of the runs
   taken one by one, so that a few runs that deliver nothing cannot hide behind the total. The
   denominator is every record submitted: all are submitted 27 minutes after the calls at the
   latest, 3 minutes before the close.
3. **QSY effectiveness, on the same seeds.** Over all seeds, the runs with QSY accept at least
   as many records as the runs without it, and connect no fewer pairs within 10 minutes. The
   discovery frequency carries less traffic with QSY: fewer bursts sent on it, over all runs.
   Records still unresolved at the close count as not accepted in both runs. The difference on
   each seed is reported too; a single seed is not judged alone, since twelve stations that
   collide in a different order can move a few records either way.
4. **The order.** These criteria are fixed first. A shortfall is diagnosed record by record,
   finding where each record that was not accepted stopped, before any timer, retry or
   scheduling rule changes. The nightly seeds then run against one fixed commit.
