<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0079 The gateway's transmit path: grants, outcomes, readiness and inputs

- Task: after 0.1.0 (external review, findings 32, 44, 45, 46, 47, 48)
- Status: accepted
- Wire impact: none

## Decisions

1. **A refused submission releases its grant (32).** The port keys under a grant before it hands
   the job to the adapter. If the adapter refuses it (QueueFull) or the submission fails, no job
   event will ever end the grant, so the port releases it at once and reports the refusal;
   nothing was sent.
2. **Nothing is keyed before the adapter is ready (44).** The transmit controller starts with
   the adapter not ready and keys only after it has said READY or given a channel assessment,
   which only a ready adapter does. Radio readiness (PTT verified, CAT answering) and modem
   readiness stay separate checks; neither implies the other.
3. **A watchdog cut is never reported as sent (45).** When the controller's watchdog drops PTT,
   it asks the adapter to stop the job, and the job's end is reported to the transport as not
   sent, whatever the adapter says afterwards: the controller could no longer vouch for the
   burst. It goes again, and the peer's duplicate handling covers a copy that did arrive.
4. **A burst completed on the air is sent, even if the job fails after it (46).** TX_COMPLETED
   seen under the grant means the whole burst left; a later FAILED (a link-ARQ step, say) does
   not undo that. The transport is told it was sent, and the protocol's own acknowledgements
   settle the rest.
5. **Malformed requests cannot be built (47).** A transmit request with a non-positive airtime or
   dial frequency, or an empty or reversed occupied band, is refused when made; the duty cycle
   also refuses a non-positive airtime.
6. **Tuner settings are refused until tuner control exists (48).** The station file keeps the
   schema, but a tuner kind other than `none`, or `tune_on_new_frequency = true`, is refused with
   what to write instead, rather than looking active and doing nothing. Station setup (T5.8)
   brings tuner control and lifts this.
7. **Evidence.** A submission refused after keying releases PTT and the next one goes; job ends
   for each case (completed then failed, failed, cut then completed); a fresh controller refuses
   until ready; malformed requests and tuner settings refused. The new tests fail on the code
   before.

*Changed in 0090: a built-in tuner reached through rigctld is allowed, with the bands where a tune may transmit (point 6); external tuners and tune_on_new_frequency stay refused.*

*Changed in 0119: point 3 holds for every early end of a transmission, not only the watchdog's.*
