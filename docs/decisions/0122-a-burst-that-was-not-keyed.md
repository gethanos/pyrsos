<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0122 A burst that was not keyed

- Task: for T7.8
- Status: accepted
- Wire impact: none

## Context

`RadioPort.transmit` takes a burst or refuses it at once, and a refusal puts the queue back as it was. On a real
radio the port has to ask something first, such as where the dial is, and then look again whether the channel is
still clear. When the answer is no, the refusal has already been given up. The only way left was to
report the burst as failed. That counts as a local failure of every record part in it, of which each may
have six (0035), and frames that no machine queues again, such as a RECORD\_ACK, are lost.

## Decisions

1. **`StationRuntime.not_keyed(reason, retry_at)` is the same refusal, come late.** Nothing was on the air, so no
   machine is told and no failure counts. The frames are first in line again, in their order and with their
   sequence numbers, and channel access starts again.
2. **What was withdrawn meanwhile does not come back:** the frames of a cancelled record, a closed channel or a
   closed session, a RECORD\_ACK that a newer one replaced, and those a retune withdraws. The queue remembers the
   frames that are with the radio, and every withdrawal applies to them too.
3. **One copy waits,** as 0032 says: a repeat queued while the first was with the radio goes when the first
   comes back.
4. **It is for causes that pass.** Each return starts channel access again, so nothing in the transport ends a
   cause that stays, such as a dial that remains elsewhere. The port has to inhibit the station then.
