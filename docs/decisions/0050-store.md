<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0050 The gateway store

- Task: T5.2
- Status: accepted
- Wire impact: none

## Decisions

1. **SQLite, durable by configuration.** `gateway/store` opens the database in WAL mode with
   `synchronous=FULL`, foreign keys on and a busy timeout. Schema changes are numbered
   migrations, each applied once in its own transaction and recorded in `user_version`; a
   migration that fails leaves the previous schema, and a store from a newer gateway is
   refused. A migration is never edited after it ships.
2. **One transaction per received message** (spec 10.3). `commit_if_new` writes the
   duplicate entry and the message inside one `BEGIN IMMEDIATE` transaction. The duplicate
   store's primary key (peer, UID) lets the database itself refuse a second copy, so two
   processes storing the same message at once store it once; the other finds the entry and
   the record is accepted as a duplicate. The inbox row also refers to its duplicate entry.
3. **Never accepted on anything volatile.** `apps.im.Inbox` is the Pyrsos-IM record handler:
   validate, then commit or find the duplicate, then accept. A commit that fails rejects with
   0x93, retryable (M04); a message committed before a crash is a duplicate on the retry and
   is shown once (M05).
4. **Session ID halves across restarts** (spec 4.2, revision 10). The runtime keeps the halves
   it used in a `HalfHistory`, written to the store before a half is used. Each is stored with
   its UTC time when the station has one, and without otherwise; at start-up a half with a
   time keeps the rest of its 24 h horizon, one without gets a full horizon from the restart,
   which is never too early. If the store cannot be read at start-up, the station refuses
   sessions for the horizon: `connect` raises `SessionsUnavailable` and requests get
   SESSION_REJECT busy with the time left as retry-after. After that the history continues in
   memory. If a half cannot be written, it is not used, and the session is refused the same
   way.
5. **Evidence from real processes.** A child process crashes with `os._exit` after the
   duplicate entry, after the message, just before the commit and just after it: the parent
   finds both rows or neither, and both only after the commit. Two processes store one message
   at once: one stores, one finds a duplicate. One process uses every half but one and exits;
   a new process's runtime picks exactly the one left.
