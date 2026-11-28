<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0063 No record sends from inside the runtime's event handling

- Task: T5.9 (found by the M5 scenario)
- Status: accepted
- Wire impact: none

## Context

`send_record` returns the new record's ID. It read the ID from the sender state, posted the
send and handled the event queue. Called from inside the runtime's own event handling (a
listener or handler), the queue is already being handled, so the send was only queued: every
such call read the same, stale ID, and a refusal could not be seen. The gateway did exactly that:
when a new session's Pyrsos-IM channel opened, the outbox sent its waiting messages from the
`channel_open` listener. Three messages in flight when a session closed were all told record ID
0 in the next session; the first ACCEPTED marked the wrong message Delivered and the other two
stayed Sending for ever.

## Decisions

1. **`send_record` and `send_datagram` refuse to run inside the runtime's event handling,**
   raising an error that says to schedule the call. A wrong answer is no longer possible, only a
   loud one.
2. **The gateway's outbox, woken by `channel_open`, sends through the scheduler** at the same
   moment of time, once the runtime has finished handling its events.
3. **Evidence.** A test opens a channel while three long messages are in flight in a session
   that is then closed: all three are Delivered and stored once. Another sends from a
   `channel_open` listener and gets the error, for records and datagrams. The M5 scenario, which
   found it in 18 of its first 18 checks, now passes.
