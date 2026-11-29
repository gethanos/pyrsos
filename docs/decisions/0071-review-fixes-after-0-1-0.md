<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0071 Fixes from the external review after 0.1.0

- Task: after 0.1.0 (an external source review; each finding verified against the code here)
- Status: accepted
- Wire impact: none; specification revision 12 is editorial and clarifying

Every fix has a test that fails on the code before it.

## Transport

1. **A record being cancelled never re-queues a fragment.** The frame-not-sent path put back
   a fragment that was with the modem when the record was cancelled; it now lets it go, as
   every other path does for a cancelling record (spec 7.6).
2. **A recovering session holds its frames.** While a session is in LINK_RECOVERY its own
   frames (records, acknowledgements, datagrams, probes) wait, kept, on both sides; only
   RESUME and RESUME_ACK go out; a send during recovery is deferred, not refused; a burst
   finishing mid-recovery does not let the next one go (spec 8.3). The rule is one predicate
   on the transmit queue, `HELD_PHASES`; QSY joins it when M6 builds QSY.
3. **The robust fallback is carried out.** `RequestRobustMode` makes the session send robust
   until the peer answers again (a RECORD_ACK or LINK_PROBE_REPLY), then data returns to the
   link's own mode.
4. **Close works in every phase.** On a pending call it declines (reason 4, so the caller is
   told); on an answered but unconfirmed session it starts DISCONNECT; in recovery it abandons
   recovery and closes; repeated, it changes nothing.
5. **A closed session answers RESUME.** Only open sessions hold back the unknown-session
   answer; a closed one lingering to answer duplicate DISCONNECTs no longer silences it.

## Gateway

6. **The transmit controller latches its inhibit first** and treats a failing unkey, read-back
   or direct release as `ptt_unverified`; recovery needs the radio to read back released and
   healthy (with 0070 for start-up).
7. **Adapter health reaches transmission.** RESTARTING and FAILED abort and stop new
   transmissions until READY, in a latch of their own; READY never clears a radio fault.
   DEGRADED keeps transmitting and names its reduced capabilities from a defined set
   (`snr_reporting`, `busy_detection`, `rate_control`, `timing_accuracy`); a reduced capability
   grants nothing (spec 3.5 item 6 and 13.3, revision 12).
8. **API retries before limits.** An Idempotency-Key already used returns its message, or 409
   if the message differs, before the rate limit and queue cap; only new submissions meet them.
9. **A request-size limit.** Bodies over 64 KiB are refused with 413 before parsing and before
   authentication, declared or streamed; `text` has a length limit; the 4,096-byte check stays.

## Not changed now

- **History retention and pagination.** The store keeps every message and idempotency key, and
  the API returns all messages at once. Not a correctness defect; a task before the gateway runs
  continuously on a real radio, with a retention period for idempotency keys long enough that
  pruning never turns an old retry into a second message.
- **Observed while testing 5, to examine next:** a peer's final CALLSIGN_ID, sent in the
  session envelope as its session closes, can end the other side's recovery as if the link were
  back, if that frame is the first one heard. The session then resumes on one side only, until
  liveness notices. Whether a closing peer's frames should count for recovery is a question for
  the next review round, with the specification (8.3, 8.4).
