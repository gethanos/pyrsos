<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0093 Store errors in the API

- Task: after the first public release (store errors in the API)
- Status: accepted
- Wire impact: none

## Context

The gateway's API reads and writes the SQLite store on almost every request: the bearer
token is looked up in it, and the message lists and submissions live in it. A database
error while the gateway ran (a full disk, an I/O error, a lock held past the busy timeout)
reached a client as a bare 500 with no stated reason, and the log did not say which request
failed. The submission path turned its own database errors into the inbox's error,
`InboxUnavailable`, which belongs to the inbox's interface, not the outbox's.

## Decisions

1. **One store error.** A store method that fails on a database error once the store is open
   raises `StoreFailed`, naming the method. Methods that serve another interface keep that
   interface's error: the inbox's commit raises `InboxUnavailable` (the inbox answers 0x93),
   and the session ID halves raise `StoreUnavailable` (a session request answers 503 with
   `Retry-After`). The idempotent submission raises `StoreFailed`; a transaction it was in is
   rolled back. A database error while the store opens stays `StoreError`, refusing start-up.
2. **The API states it.** `StoreFailed` answers 503 with the stable error `store_unavailable`,
   on every endpoint. The cause (the method and the database's message) is logged at error
   level with the request's method and path, and is not sent to the client.
3. **A token that cannot be checked is not refused.** The token lookup is a store read, so a
   failing store answers 503 rather than 401: the client's token may be valid. A request with
   no token at all is still refused with 401. The event stream closes with 1013 (try again
   later) and the reason `store_unavailable`.
4. **A failed submission is sent again with the same key.** A failure after the submission's
   commit leaves the message stored and still answers 503. The same `Idempotency-Key` sent
   again returns that message and queues nothing new (spec 13.2, G01). The web interface keeps
   the key and the text after `store_unavailable` and says that sending again will not send
   the message twice.
