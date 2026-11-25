<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0033 Record-layer guarantees

- Task: T4.1, before the record machines
- Status: accepted
- Wire impact: none

## Context

M4 delivers application records over a session (spec 7.2 to 7.7). These are
the guarantees the record machines of T4.1 to T4.6 implement and test, stated
before the code so each task checks against the same list.

## Guarantees

1. **Identity.** A record is identified by (session, channel, direction, record
   ID). Record IDs are consecutive per channel and direction from 0; a sender
   has at most 256 outstanding per channel and never reuses an ID that is
   outstanding or within the last 256 completed. A frame is identified by its
   sequence number. They are independent: a retransmitted fragment is a new
   frame with a new sequence number and identical fragment bytes (R04).
2. **Fragments.** A record that fits one frame within the MTU is sent as
   RECORD_SINGLE, any longer one as fragments that fill the MTU except the last.
   Fragment bytes and count never change for a record.
3. **Local completion is not delivery.** A fragment counts as sent only when its
   burst completed on the air (decision 0030). A record's outcome is decided
   only by the peer's RECORD_ACK: ACCEPTED, REJECTED with a reason, or, when
   retries or the record's lifetime run out, "delivery unknown" if any fragment
   was ever on the air and "not sent" otherwise. A link-level acknowledgement
   never changes record state (invariant 4).
4. **ACK timing from the air.** The ACK timer for a record starts when its polled
   frame is on the air, uses the measured round trip (smoothed RTT plus four
   variances, 3 to 60 s, doubled per timeout, Karn's rule for retransmitted
   records), and on timeout only fragments not yet held are resent, POLL set on
   the last one. Retries are bounded per fragment (6).
5. **Held is monotonic.** The sender accumulates held fragment indexes across
   all RECORD_ACKs for a record and never clears one; an entry with bits beyond
   the count is ignored. RECEIVED stops fragment retransmission.
6. **Exactly-once delivery to the application.** The receiver hands a record to
   its application once; a duplicate fragment, a retransmission after a lost ACK
   or a poll gets the record's recorded final status again, never a second
   delivery (invariant 3, T4.2 to T4.4).
7. **ACCEPTED means the application owns it.** RECEIVED (the transport holds the
   bytes) and ACCEPTED (the application took responsibility, durably where the
   profile requires) stay distinct, observable states (spec 7.5).
8. **Closing ends records once.** A channel that closes ends its records
   REJECTED 0x03 on both sides, exactly once (decision 0026, H02). A session
   that ends ends its sender's outstanding records with "delivery unknown" or
   "not sent"; incomplete received records are discarded, and only application
   acceptance survives.
9. **A failed burst is not a send.** A fragment whose burst failed, was cancelled
   or was dropped for a busy channel is queued again at once (K02). Such local
   failures have their own limit and never use the delivery retries.
   *Corrected in 0035; this point first said they counted against the retry
   limit.*
10. **Credit.** New fragments never exceed the peer's last advertised credit;
    retransmissions consume none (invariant 9, T4.5).
11. **Bounded.** Outstanding records, incomplete records, reassembly bytes,
    caches and retries all have limits (spec 7.2, 7.3, invariant 5).
