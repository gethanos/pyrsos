<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0055 API review: TLS pair, repeated session requests, the gateway extra

- Task: with T5.6 (follows 0054)
- Status: accepted
- Wire impact: none

## Decisions

1. **The TLS pair is loaded, not only named.** When the station file sets `api.tls_cert` and
   `api.tls_key`, start-up loads them into a TLS server context (TLS 1.2 at least) right after
   reading the station file. Files that cannot be read, or a certificate and key that are not a
   pair, stop the gateway with the reason before logging, the store or the radio are opened.
2. **A repeated session request returns the session it opened.** `POST /api/v1/sessions` for a
   peer that already has a session this station opened, and that is not closed, answers 200
   with that session instead of starting a second attempt; once it is closed, a new request
   opens a new session (201). Closing a session that is already closed is harmless (204).
   Both remain operator-only.
3. **The gateway extra stands alone.** A CI gate installs `.[gateway]` into a clean environment
   and imports the API and start-up modules, so the extra never depends on the development
   dependencies.
4. **Confirmed, unchanged:** idempotency keys belong to the authenticated client and are never
   deleted; only token hashes are stored and no response or log line carries a token; rate
   limits count authenticated clients and no forwarded header is read.
