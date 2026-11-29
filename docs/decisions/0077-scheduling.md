<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0077 Scheduling: fair rounds, retransmissions in their class, five quality classes

- Task: after 0.1.0 (external review, findings 7, 79, 39; 79 decided with the reviewer)
- Status: accepted
- Wire impact: none; specification revision 12 (7.9, 11.6)
- Refines: 0044

## Decisions

1. **Deficit round robin plays the rounds a large frame needs (7).** With no flow's deficit
   covering its head frame, the scheduler sent the first flow's frame after one quantum, so a
   frame larger than the quantum took more than its share. Now the choice is the flow covered
   after the fewest rounds, as DRR would serve it, and taking it plays those rounds for every
   waiting flow of the lane. A frame is never sent before its deficit covers it.
2. **Retransmissions stay in their channel's class (79).** The separate retransmission lane above
   all data is gone: a retransmission takes its channel's class and goes before new data there.
   A lost fragment of a chat message still beats new chat messages; a bulk transfer's retries
   can never delay interactive traffic. No global lane and no airtime allowance: the retry limits
   bound retransmission. DRR applies to retransmissions as to new data, large frames included.
   A paused class pauses its retransmissions too.
3. **All five quality classes (39).** Good: everything. Fair: bulk waits. Poor: interactive and
   control only. Very poor: control, and records that fit one frame with at most 128 bytes of
   application data (local policy, `very_poor_limit`); fragments and datagrams wait. Lost:
   control only, and every connected session enters recovery (8.3), as a lost link makes it.
   One predicate, `_quality_allows`, holds the whole rule, control included; each change takes
   effect at the next choice, in either direction.
4. **Evidence.** Byte-fair sharing between 600-byte and 60-byte flows with a 256-byte quantum,
   for new data and for retransmissions; bulk retries never ahead of interactive data; every
   quality class down and back; Lost starting recovery with data held. The new tests fail on the
   code before.
