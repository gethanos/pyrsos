<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0081 Fixes from a review of main

- Task: after 0.1.0 (external review of main)
- Status: accepted
- Wire impact: none

## Decisions

1. **Message lists come in pages.** `GET /api/v1/messages` returns at most `limit` messages of
   each list (default 200, at most 1,000), newest first by store ID; `inbox_before` and
   `outbox_before` ask for messages strictly older than an ID; `next` gives each list's cursor,
   null at the end. The lists keep their fields, and each entry now carries its `id`. Store IDs
   only grow (SQLite gives a new row the largest ID plus one, and nothing deletes the newest
   row), so a message arriving while a client pages is newer than every page it walks: no gap,
   no duplicate, no snapshot needed. Pages follow arrival order; the display order (created
   time, spec 10.4) is the client's to apply. Paging deletes nothing; retention is a separate
   decision, taken after field use. The web interface walks the pages.
2. **Validation errors never echo the input.** A lone UTF-16 surrogate in a message was already
   refused by validation, but the error response echoed the input back, failed to encode it, and
   became a 500. Errors now say what was wrong and where, without the input.
3. **Profile ID 0x0000 is never sent.** Spec 5.8 reserves it as invalid. Both encoders, Python and
   Rust, refuse it; decoding still accepts it, so the session layer can refuse it (decision
   0009): no station supports it, so a request offering it is rejected with reason 2.
   The differential check of the two codecs re-encodes what it decodes, and reports such a
   frame as not sendable on both sides.
   The fuzz and property tests that re-encode what they decode share one round-trip check,
   which expects exactly this; the nightly's fuzzing found the one that had been missed.
   The Rust encoder keeps a beacon's TLVs as bytes, so it now also refuses 0x0000 in the
   beacon's profile lists (TLVs 0x02 and 0x03), as the Python encoder does; the nightly's
   differential check found the beacon it had let through.
4. **Link metrics carry what spec 11.6 lists.** Bandwidth, the frame error estimate and the link
   retransmission count join the adapter's Metrics, and `link.metrics` carries each report's age
   in milliseconds, from two times in the adapter's own clock.
5. **A resume that cannot be honoured is answered.** An event-stream client that asks to resume
   with a malformed `since` or `run` gets `resync`, as for a resume from a point no longer kept,
   instead of a silent fresh start.
6. **Not changed:** channel access leaving CLEAR on a busy channel was examined and reproduced no
   path to a transmission without listen and backoff: a withdrawn record leaves its RECORD_CANCEL
   queued, which consumes the CLEAR. A future change that queues nothing on withdrawal should
   look at it again.
7. **Evidence.** Each fix has a test that fails on the code before (the resume test hangs there:
   the old gateway sends nothing), the Rust test included.
