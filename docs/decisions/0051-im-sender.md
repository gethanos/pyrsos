<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0051 Pyrsos-IM sender states, retry by UID and expiry

- Task: T5.3
- Status: accepted
- Wire impact: none

## Decisions

1. **The UID before anything else.** `Outbox.submit` stores the message as Queued, UID
   included, before anything reaches the transport. The UID never changes: every retry, in
   any session and after any restart, carries it, and the receiver's duplicate store shows the
   message once (M03).
2. **States are what happened** (spec 10.4). Sending means handed to the transport, never
   delivered; only the transport's ACCEPTED makes a message Delivered. A REJECTED without
   bit 7 fails it with the receiver's reason; one with bit 7, "delivery unknown" and "not
   sent" make it Pending retry. A message longer than the peer's maximum text fails before it
   is sent (10.1).
3. **One conditional update per change.** Each move is applied in the store only while the
   message is in a state it may leave, so the stored result does not depend on the order of
   two events: Delivered is final; a message Failed by expiry still becomes Delivered if
   ACCEPTED arrives, because that is what happened; nothing else leaves Failed. Tests run
   ACCEPTED against expiry, ACCEPTED against restart recovery and REJECTED against expiry,
   in both orders.
4. **Expiry** (simulation default 24 h from submission) is checked before each send. A
   message in flight is handed to the transport with the time it has left, and the transport
   cancels it at expiry (7.6, 7.9); its REJECTED 0x05 then fails it as expired. The expiry is
   stored as UTC when the station has a time; after a restart without one, the message gets a
   full expiry from the restart.
5. **Retries** wait 30 s after a retryable outcome, doubling to 10 minutes, and go out when a
   Pyrsos-IM channel to the peer is open: at once when one opens, otherwise at the next
   minute's check.
6. **After a restart,** Queued, Sending and Pending-retry messages become Pending retry and
   are sent again with their UIDs; Delivered and Failed ones are left alone.
7. **The transport offers applications** `on_record_result`, `on_session_event` and
   `channels_to`, so an application learns outcomes and open channels without reaching into
   the state machines. `gateway.im.ImService` joins the inbox, the outbox, one runtime and one
   store.
8. **Evidence.** M01 (a Greek message of several fragments arrives exactly), M02 (invalid
   UTF-8 is rejected 0x10), M03 (the same UID in a new session is accepted and shown once),
   and a message that crosses three gateway runs, stopped before sending and again after B
   stored it but before A heard, ending Delivered at A with exactly one entry at B.
