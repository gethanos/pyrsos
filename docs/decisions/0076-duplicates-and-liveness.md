<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0076 Duplicates get their answers; only awaited replies show liveness

- Task: after 0.1.0 (external review, findings 13, 85, 86, 87)
- Status: accepted
- Wire impact: none; the specification already required all of it (8.1, 8.2, 8.5, 9.3)

## Decisions

1. **Duplicates reach every machine that must answer them (13).** The runtime gave a frame the
   anti-replay window classed as a duplicate only to the session machine. Repeated record data
   and RECORD_CANCEL now also reach the receiver, which reports the record in the next
   RECORD_ACK (at once if the repeat polls) or answers the cancel with the record's current
   final status. Nothing is delivered again, and no timer moves.
2. **Probe replies are kept per probe (85).** Each side keeps its replies to the peer's last
   eight probes, keyed by probe and transition ID, so a delayed duplicate of an older probe still
   gets the reply it got. The initiator now answers duplicates of the responder's probes too.
3. **Only an awaited reply answers a probe (86).** A LINK_PROBE_REPLY for a probe that is not
   among those still unanswered changes nothing, not even timers (8.1). Other valid frames from
   the responder refresh the silence timer but do not answer a probe, so three unanswered
   probes still mean the link is lost (8.2), whatever else arrives. A resume or a completed QSY
   counts as the link confirmed.
4. **A repeated DISCONNECT is answered after the close (87),** whether it arrives as a new copy
   or as an exact link-layer repeat the window reports as a duplicate (8.5, 9.3).
5. **Evidence.** State-machine tests for each case, a runtime test feeding a record frame's exact
   bytes a second time, and each failing on the code before.
