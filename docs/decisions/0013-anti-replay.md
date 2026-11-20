<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0013 Anti-replay window

- Task: T1.7
- Status: accepted
- Wire impact: none

## Context

Spec 4.4 defines the receive algorithm for sequence numbers: accept, duplicate
or stale, with no delivery order. T1.7 implements it for A01 to A04 and the W
vectors. A05 (unknown Session ID) needs the session table of T3.6, and A06
(restart within the presence TTL) needs the start-up silence of the transport
runtime; both rest on this window.

## Decisions

1. **Location.** `transport/antireplay.py`, as Guide 5 places anti-replay in the
   transport: it needs per-session and per-source state, which the codec must
   not hold. Guide 6.8 documents the interface.
2. **One integer as the bitmap.** Bit k set means `highest - k` was accepted,
   for k below the window. Shifting on a newer frame masks to `window` bits,
   so memory is fixed whatever arrives, and a jump of a window or more clears
   every old bit.
3. **`check` classifies and records in one call.** The spec accepts at step 7,
   before the payload is parsed at step 8. A frame accepted at step 7 and
   then found malformed stays recorded; a later copy has the same bytes (the
   sender never reuses a number for different bytes, 4.4) and would fail the
   same way, so nothing is lost.
4. **Discovery state per source** is a `ReplayWindow` keyed by callsign. Only an
   accepted frame refreshes the source's idle time: duplicates and stale
   frames, which a restarted station's new random start can produce, must not
   keep the old state alive, or the station would stay stale. A source idle
   for the limit is treated as never heard, so its next frame is accepted.
   `expire` sweeps idle sources so memory follows the stations recently heard.
5. **Time is passed in** (`now_ms`), like every timer in the transport, so the
   simulator replays exactly (spec 15.1).
6. **Tested against an independent model.** A property test compares the
   bitmap window with a plain-set model of the spec 4.4 steps on clustered
   and random sequences, and checks that no number is accepted twice within
   half the sequence space (Guide 7.1).
