<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0056 WebSocket events

- Task: T5.6
- Status: accepted
- Wire impact: none

## Decisions

1. **One event shape.** `{"seq", "type", "data"}`, plus `"time"` (UTC seconds) when the station
   knows it. Sequence numbers increase by one per event across the whole gateway.
2. **The types of spec 13.2.** `station.heard` (first heard, or presence or reachability
   changed), `session.<kind>` for every event of the session machines (`request`,
   `connected`, `rejected`, `declined`, `failed`, `cancelled`, `closed`, `link_lost`,
   `resumed`, `channel_open`, `channel_closed`, `channel_refused`, `peer_error`,
   `qsy_not_negotiated`), `record.<outcome>` (`accepted`, `rejected`,
   `delivery_unknown`, `not_sent`), `message.queued|sending|delivered|failed|pending_retry` (each
   outbox change of state, published only when the store's conditional update really moved the
   message, 0051), `radio.fault` and `radio.recovered` (from the fault log, so once per fault),
   and `link.metrics` (what the modem reports; the gateway's adapter glue publishes it, T5.9).
   One addition: `message.received`, a new message stored in the inbox, so a client need not
   poll for incoming messages; duplicates and rejections publish nothing. Spec 13.2 is
   informative and will list it in its next revision. *Done in revision 11, with its payload.*
3. **Sources hear, they do not reach in.** The runtime offers `on_station` beside its record
   and session listeners; the outbox, the inbox and the fault log each keep a list of listeners.
   The event bus subscribes to them; nothing in the transport or in Pyrsos-IM knows the bus.
4. **Authentication in the first message.** A browser cannot set an Authorization header on a
   WebSocket, and a token in the URL would end up in logs, so the first message must be
   `{"token": ..., "since": ...}`; without a valid token within 10 s the stream closes with code
   4401. Nothing a client sends afterwards is acted on: the stream is a view, never a way to
   transmit.
5. **Roles.** Viewers get station, session, radio and link events; users and operators also get
   record and message events, which carry message text.
6. **Missed events.** *Corrected in 0058: resuming also needs the run identifier, since sequence numbers start again when the gateway restarts.* The bus keeps the last 1,000 events. A client that reconnects with the
   sequence number of the last event it saw gets what it missed, in order, followed by live
   events; if some are no longer kept it gets `{"type": "resync"}` and reloads state from the
   REST API.
7. **Slow clients.** Each client has a queue of 500 events; a client that lets it fill is closed
   with code 4008 and resumes with `since`, so a stalled browser can never hold the gateway's
   memory.
8. **Threads.** Events are handed to each client's own event loop with `call_soon_threadsafe`,
   so the bus works whether the runtime and the server share a loop (the gateway) or not (tests).
9. **Evidence.** A message exchange between two simulated gateways produces, at the sender,
   `station.heard`, `session.connected`, `session.channel_open`, `message.queued`, `sending`,
   `delivered` in that order and `record.accepted`, and at the receiver one `message.received`
   with the text; every type matches spec 13.2. Streams: no token, a wrong one or a first
   message that is not JSON closes with 4401; a viewer's stream carries no message or record
   events while a user's does; reconnecting with `since` returns exactly the missed events, or
   `resync`; a client that cannot keep up is closed with 4008.
