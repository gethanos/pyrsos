<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0035 Delivery retries and local failures counted apart

- Task: with T4.2
- Status: accepted (corrects 0033 point 9)
- Wire impact: none

## Decisions

1. **Two failure classes.** A fragment that went on the air and got no RECORD_ACK
   is a delivery attempt. A fragment whose burst failed, was cancelled or was
   dropped for a busy channel never left the station; that is a local failure.
2. **Two counters per fragment.** `tries` counts sends on the air; after 1 + 6 of
   them without the fragment being held, the next ACK timeout ends the record
   (spec 7.6). `failures` counts local failures; the seventh ends the record.
   Local failures never use the delivery retries, and the local limit keeps an
   adapter that fails every burst from retrying forever (invariant 5).
3. **Outcome.** Either limit ends the record as "delivery unknown" if any fragment
   was ever on the air, otherwise "not sent".
4. **Round-trip samples.** Only a delivery retry makes the next RECORD_ACK
   ambiguous for Karn's rule; a local failure does not, since nothing went out
   twice.
