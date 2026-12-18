<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0097 The simulator channel for many stations: hearing, collisions and capture

- Task: T6.1
- Status: accepted
- Wire impact: none

## Context

Until M5 every scenario had two stations. The channel (decision 0020) gives each direction of
each station pair its own path and makes a transmitting station deaf to arrivals (decision
0021), but two bursts arriving at the same receiver at the same time are both delivered. With
ten or more stations on one calling channel (M6), simultaneous beacons and requests, hidden
terminals and capture decide what the protocol achieves, and the performance report means only
what the channel model makes happen. This note fixes that model before it is built.

The model is an abstraction for testing the protocol, not a radio-frequency simulation. It must
be deterministic for a seed, simple enough to reason about from a capture, and explicit about
what it leaves out.

## Decisions

1. **Hearing.** A station hears another only where the path between them is audible. A path is
   audible unless the scenario declares it not audible, in each direction separately; a burst on
   a path that is not audible never arrives and never interferes. A hidden terminal is a
   scenario where A hears B and B hears C, but A and C do not hear each other.
2. **Arrivals.** An arrival is a burst that reaches a receiver after the path's loss and fading
   (decision 0020): only arrivals are decoded, interfere, or keep the receiver's busy detector
   busy. A burst lost on a path neither arrives nor interferes there.
3. **Deafness first.** A receiver that transmitted at any time during an arrival hears nothing
   of it, as now. Collisions are decided only among the arrivals a receiver could have heard.
4. **Collisions.** Two arrivals at the same receiver overlap when their intervals intersect,
   ends included, the rule deafness uses. Partial overlap counts the same as full overlap: the
   model has no error correction that could save part of a burst. Before T6.2 every station is
   on one channel; from T6.2, only arrivals on the same frequency overlap.
5. **Capture.** An arrival that overlaps others survives only if its signal-to-noise ratio (the
   path's, decision 0045) exceeds that of every arrival it overlaps by at least the capture
   margin; otherwise it is lost. With equal ratios both are lost. The margin is a channel
   parameter, 6 dB by default; it is a simulation choice, not a measured modem figure, and every
   report states the value it used.
6. **A lost arrival is lost whole.** A collided burst is never delivered, corrupted or not; this
   stands for a burst the modem fails to decode or delivers with a CRC that fails.
7. **When it is decided.** A collision is decided when the arrival ends. Every burst that can
   overlap it was sent no later than its own arrival started, so the runner has already handed it
   to the channel by then, and the result depends only on the seed.
8. **No new randomness.** Collision and capture draw no random numbers. Every path keeps its own
   stream, so two-station scenarios, where only deafness can stop an arrival, give the same
   captures as before for the same seed.
9. **Captures.** A collided arrival is written to the `.pyrcap` capture as a `collided` record,
   with the sender, the frame and the senders of the arrivals it overlapped. This adds a record
   kind, so the capture format becomes version 2; version 1 captures still read.

## Not modelled

Frequency offsets within the passband, adjacent-channel interference, partial decoding and the
gain of combining repeated copies, near and far effects other than through the paths'
signal-to-noise ratios, and propagation physics. A scenario that needs one of these adds it
with its own note.
