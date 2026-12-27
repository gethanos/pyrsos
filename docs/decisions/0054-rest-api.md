<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0054 The gateway's REST API

- Task: T5.5
- Status: accepted
- Wire impact: none

## Decisions

1. **FastAPI, endpoints on the event loop.** `gateway/api` serves `/api/v1/status`, `/radio`,
   `/stations`, `/sessions` (list, open, close) and `/messages` (list, submit). Every endpoint
   and dependency is `async`, so requests run on the event loop that drives the station runtime
   and never alongside it; the store is opened so that loop may use it whichever thread opened
   it. *Corrected in 0057: the store no longer relies on one loop; every call is
   serialized by its own lock.*
2. **Every request needs a bearer token,** whatever the client's address (G03). The store keeps
   only the token's SHA-256; a token is printed once when issued
   (`python -m pyrsos.gateway.tokens STATION_FILE add NAME ROLE`) and can be revoked, which
   keeps the client's past submissions attributed. *Changed in 0145: the page on the gateway's own
   computer gets a token by itself, and an operator makes and revokes tokens on the page.*
3. **Roles** (spec 13.2): viewer reads state; user also submits and reads messages; operator also
   opens and closes sessions. No endpoint exposes PTT or raw radio control, so no role can key
   the radio; a refused session (no Session ID half history) is 503 with Retry-After.
4. **Local unless configured** (spec 13.2). `[api] listen` defaults to 127.0.0.1; any address
   that is not loopback is refused at start-up unless `tls_cert` and `tls_key` are set.
   *Changed in 0146: without them it serves the local network only.*
5. **Idempotency keys** (spec 13.2, G01). A submission must carry an `Idempotency-Key` header of
   1 to 128 characters. The key and the new Queued message are written in one transaction
   before anything is queued; the same key from the same client returns the existing message
   (200, not 202) and queues nothing; the same key with a different message is 409. Keys are
   per client.
6. **Rate limits** (spec 13.2): at most `submissions_per_minute` (default 20) per client in any
   minute, and at most `max_queued` (default 100) open messages per client; both answer 429
   with Retry-After.
7. **Evidence.** G01: a browser submits, loses its connection and submits again with the same
   key: one outbox entry, one RECORD_SINGLE on the air, one inbox entry at the peer, Delivered.
   G03: a remote client without a token gets 401 from every endpoint and changes nothing, and a
   station file opening the API beyond localhost without TLS is refused.
