<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0078 Channel access and the adapter contract

- Task: after 0.1.0 (external review, findings 29, 30, 31, 36, 37, 38; 30 decided with the reviewer)
- Status: accepted
- Wire impact: none; specification revision 12 (3.5, 13.3)

## Decisions

1. **Assessments carry their time (29).** A BUSY or READY event must say when the assessment was
   made, in the adapter's clock; one without a time is refused. Every adapter stamps them.
2. **The channel is UNKNOWN, BUSY or QUIET (30).** With a busy detector, channel access starts
   UNKNOWN and listens only from a QUIET assessment: unknown is never clear, and waiting is still
   bounded by the maximum deferral. A detector reports every change, so its latest assessment
   holds until the next, or until the adapter restarts or fails, which makes the channel unknown.
   An assessment made before one already received is late and ignored. An adapter declares
   whether it has a detector (`channel_sensing`); without one, the listen period and backoff
   decide alone (spec 6.2, "where available"). The simulated modem's detector gives its first
   assessment when the station is assembled, and reports every change as before.
3. **The energy threshold is the busy detector's (31).** The adapter's detector applies it; the
   transmit controller, the last gate before PTT, keeps the latest assessment and keys only on a
   quiet one at least the listen period old, refusing on busy (`channel_busy`) and on unknown
   (`channel_unknown`). Configuring the threshold for a real detector comes with station setup
   (T5.8).
4. **Capabilities are validated (36).** API version, profiles, MTU and discovery maximum (at least
   64), modes and robust mode, link ARQ, queue, timing uncertainty and frames per burst; an
   impossible declaration is refused with every problem named.
5. **Arrival times reach the runtime (37).** A received frame's arrival time dates presence and the
   link report, so a frame delivered late never looks fresher; protocol timers still run from now.
6. **Metrics are used (38).** An adapter's Metrics report sets the link-quality class for the
   scheduler and reaches the gateway's `link.metrics` event with all its fields, measured or
   estimated.
7. **Specification revisions follow releases.** A revision is cut only at a release; between
   releases `main` carries one working revision marked `(draft, unreleased)`, and a test keeps the
   header and the history row agreeing. CONTRIBUTING says so.
8. **Also checked (0077):** repeated Lost reports do not restart recovery; only the transition does.
