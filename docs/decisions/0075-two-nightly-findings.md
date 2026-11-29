<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0075 Two findings from the nightly run after 0.1.0

- Task: after 0.1.0 (nightly run on main after the review fixes)
- Status: accepted
- Wire impact: none; specification revision 12 (6.3)

## Context

The nightly failed on two seeds: S09 seed 1513 ("a request sent more than 5 times") and the record
scenario's seed 384 ("left keyed"). Both reproduce on every commit since R1 and not before it: R1
changed the example callsigns, which changed every seed's random course and exposed both. Neither
comes from the review fixes.

## Decisions

1. **A Request ID stays reserved toward its peer while its session lives, and 240 s after it
   closes (S09).** Request IDs were drawn at random per request. Two sessions with the same peer,
   two minutes apart, drew the same ID; the peer still held the first request's transaction (it
   keeps a closed one 120 s to answer duplicates, 6.7) and took the new request for a duplicate of
   the old, so the new session needed extra retries. A responder routes a request to any
   transaction it holds with that ID, open or lingering, so the reservation covers the session's
   whole life plus twice the linger, not a time from the draw (the reviewer caught that a first
   version counted from the draw, which a long session outlives). The initiator draws again on a
   clash. Spec 6.3 says so. The scenarios' retry check counts per peer and per transaction.
2. **"Left keyed" means keyed outside a grant (record scenario).** The invariant read the radio's
   PTT at one instant after the scenario settled; seed 384 checked it 237 ms into an ordinary
   transmission, inside its grant and its estimate. The check now flags PTT keyed with no grant, or
   past its grant's estimate, which is what "left keyed" means. Nothing was wrong in the code.
3. **Evidence.** Both seeds pass. The record scenario passes 2,000 seeds; every session scenario
   passes 2,000 seeds and M5 200, as the nightly runs them.
