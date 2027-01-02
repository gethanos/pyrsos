# SPDX-License-Identifier: AGPL-3.0-or-later
"""Numbered schema migrations of the gateway store (Guide 3, spec 13.4).

Each migration is applied once, in order, in its own transaction, and the
database's user_version records the last one applied. A migration is never
edited after it ships: a change is a new number.
"""

MIGRATIONS: dict[int, str] = {
    1: """
    -- Pyrsos-IM: received messages and the duplicate store (spec 10.3)
    CREATE TABLE im_duplicate (
        peer        TEXT    NOT NULL,
        uid         INTEGER NOT NULL,          -- 64-bit UID, stored as signed
        first_seen  INTEGER,                   -- UTC Unix seconds, NULL if unknown
        PRIMARY KEY (peer, uid)
    ) WITHOUT ROWID;
    CREATE TABLE im_inbox (
        id          INTEGER PRIMARY KEY,
        peer        TEXT    NOT NULL,
        uid         INTEGER NOT NULL,
        created     INTEGER NOT NULL,          -- sender's UTC Unix seconds, 0 = unknown
        arrived     INTEGER,                   -- UTC Unix seconds, NULL if unknown
        text        TEXT    NOT NULL,
        UNIQUE (peer, uid),
        FOREIGN KEY (peer, uid) REFERENCES im_duplicate (peer, uid)
    );
    -- Session ID halves used, kept across restarts (spec 4.2)
    CREATE TABLE session_half (
        peer        TEXT    NOT NULL,
        initiator   INTEGER NOT NULL CHECK (initiator IN (0, 1)),
        half        INTEGER NOT NULL CHECK (half BETWEEN 1 AND 65535),
        used        INTEGER,                   -- UTC Unix seconds, NULL if unknown
        PRIMARY KEY (peer, initiator, half)
    ) WITHOUT ROWID;
    """,
    2: """
    -- Pyrsos-IM: messages being sent, with their states (spec 10.4)
    CREATE TABLE im_outbox (
        id          INTEGER PRIMARY KEY,
        peer        TEXT    NOT NULL,
        uid         INTEGER NOT NULL UNIQUE,   -- fixed before the first transmission
        created     INTEGER NOT NULL,          -- UTC Unix seconds, 0 = unknown
        text        TEXT    NOT NULL,
        state       TEXT    NOT NULL CHECK (state IN
                        ('queued', 'sending', 'delivered', 'failed', 'pending_retry')),
        reason      TEXT,                      -- why it failed
        expires     INTEGER                    -- UTC Unix seconds, NULL if unknown
    );
    CREATE INDEX im_outbox_open ON im_outbox (state)
    """,
    3: """
    -- Gateway API: clients and their roles (spec 13.2), keeping only token hashes
    CREATE TABLE api_client (
        id          INTEGER PRIMARY KEY,
        name        TEXT    NOT NULL UNIQUE,
        role        TEXT    NOT NULL CHECK (role IN ('viewer', 'user', 'operator')),
        token_hash  TEXT    NOT NULL UNIQUE,   -- SHA-256 of the bearer token
        created     INTEGER                    -- UTC Unix seconds, NULL if unknown
    );
    -- Idempotency keys, written in the same transaction as what they created
    CREATE TABLE api_idempotency (
        client      INTEGER NOT NULL REFERENCES api_client (id),
        key         TEXT    NOT NULL,
        outbox      INTEGER NOT NULL REFERENCES im_outbox (id),
        PRIMARY KEY (client, key)
    ) WITHOUT ROWID;
    ALTER TABLE im_outbox ADD COLUMN client INTEGER REFERENCES api_client (id)
    """,
    4: """
    -- The frequency the operator chose for the station (decision 0119); one row or none
    CREATE TABLE working_frequency (
        only        INTEGER PRIMARY KEY CHECK (only = 1),
        dial_hz     INTEGER NOT NULL
    )
    """,
    5: """
    -- The operator paused the station (decision 0130); one row while it is paused
    CREATE TABLE paused (only INTEGER PRIMARY KEY CHECK (only = 1))
    """,
    6: """
    -- The radio's mode on that frequency, by Hamlib's name; NULL: not known; and whether the
    -- modem keeps to its robust mode there (decision 0132)
    ALTER TABLE working_frequency ADD COLUMN mode TEXT;
    ALTER TABLE working_frequency ADD COLUMN robust_only INTEGER NOT NULL DEFAULT 0
    """,
    7: """
    -- The sound card's levels in percent (decision 0132); NULL: never set by the operator
    CREATE TABLE levels (
        only        INTEGER PRIMARY KEY CHECK (only = 1),
        transmit    INTEGER,
        receive     INTEGER
    )
    """,
    8: """
    -- What the modem keeps to there are its narrow modes (decision 0137)
    ALTER TABLE working_frequency RENAME COLUMN robust_only TO narrow_only
    """,
    9: """
    -- How calls from other stations are answered (decision 0139); no row: never chosen
    CREATE TABLE answering (
        only        INTEGER PRIMARY KEY CHECK (only = 1),
        automatic   INTEGER NOT NULL,
        ring        INTEGER NOT NULL           -- the page sounds while a call waits
    );
    CREATE TABLE missed_call (
        id          INTEGER PRIMARY KEY,       -- the newest has the highest
        peer        TEXT    NOT NULL UNIQUE,
        time        INTEGER,                   -- UTC Unix seconds of the last, NULL if unknown
        calls       INTEGER NOT NULL           -- how many since it was last taken off
    )
    """,
    10: """
    -- Where the operator said the station's sound card is now (decision 0141): it holds as
    -- long as the station file names the place it was at, ``saved``
    CREATE TABLE card_place (
        only        INTEGER PRIMARY KEY CHECK (only = 1),
        saved       TEXT    NOT NULL,
        place       TEXT    NOT NULL
    )
    """,
    11: """
    -- The operator opened the gateway to the local network (decision 0146); one row while it is
    CREATE TABLE on_network (only INTEGER PRIMARY KEY CHECK (only = 1))
    """,
    12: """
    -- Whether the station sends beacons (decision 0148); no row: never chosen
    CREATE TABLE beacons (
        only        INTEGER PRIMARY KEY CHECK (only = 1),
        sent        INTEGER NOT NULL
    )
    """,
    13: """
    -- When the last one was on the air, UTC Unix seconds; NULL: none yet, or unknown
    ALTER TABLE beacons ADD COLUMN last INTEGER
    """,
    14: """
    -- Whether the gateway looks for a newer version once a day (decision 0149); no row:
    -- never chosen, so it does
    CREATE TABLE newer_version (
        only        INTEGER PRIMARY KEY CHECK (only = 1),
        daily       INTEGER NOT NULL
    )
    """,
    15: """
    -- When a device's token was last used, UTC Unix seconds, to the hour or so; NULL: never,
    -- or before this was kept
    ALTER TABLE api_client ADD COLUMN used INTEGER
    """,
    16: """
    -- The number that the station's discovery frames go on from after a restart (spec 4.4,
    -- decision 0161), beyond every one it has used
    CREATE TABLE discovery_sequence (
        only        INTEGER PRIMARY KEY CHECK (only = 1),
        next        INTEGER NOT NULL CHECK (next BETWEEN 0 AND 65535)
    )
    """,
    17: """
    -- Apps that an operator added (decision 0168)
    CREATE TABLE app (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        profile     INTEGER NOT NULL UNIQUE,
        version     INTEGER NOT NULL,          -- of its data format
        identity    BLOB    NOT NULL UNIQUE,
        name        TEXT    NOT NULL,
        release     TEXT    NOT NULL,
        author      TEXT    NOT NULL,
        licence     TEXT    NOT NULL,
        page        TEXT    NOT NULL,          -- the file
        running     INTEGER NOT NULL DEFAULT 0,
        settings    TEXT    NOT NULL DEFAULT ''  -- the app's own
    );
    -- Records received for an app, until it is finished with them
    CREATE TABLE app_record (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        app         INTEGER NOT NULL REFERENCES app (id) ON DELETE CASCADE,
        peer        TEXT    NOT NULL,
        arrived     INTEGER,                   -- UTC Unix seconds, NULL if unknown
        data        BLOB    NOT NULL
    );
    CREATE INDEX app_record_app ON app_record (app, id);
    -- Records that an app sent: its key, kept before anything is queued (spec 13.2), and what
    -- became of them, not what was in them
    CREATE TABLE app_sent (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        app         INTEGER NOT NULL REFERENCES app (id) ON DELETE CASCADE,
        key         TEXT    NOT NULL,
        peer        TEXT    NOT NULL,
        digest      BLOB    NOT NULL,          -- SHA-256 of the data
        state       TEXT    NOT NULL CHECK (state IN ('queued', 'sending', 'accepted',
                        'rejected', 'delivery_unknown', 'not_sent')),
        reason      TEXT,
        UNIQUE (app, key)
    )
    """,
    18: """
    -- For how long the records of an app were on the air, and, below zero, what the operator
    -- allowed it more (decision 0168)
    CREATE TABLE app_air (
        app         INTEGER NOT NULL REFERENCES app (id) ON DELETE CASCADE,
        at          INTEGER,                   -- UTC Unix seconds, NULL if unknown
        ms          INTEGER NOT NULL
    );
    CREATE INDEX app_air_app ON app_air (app)
    """,
    19: """
    -- Whether the station goes along with a QSY inside its band by itself (decision 0170);
    -- no row: never chosen
    CREATE TABLE moves (
        only        INTEGER PRIMARY KEY CHECK (only = 1),
        by_itself   INTEGER NOT NULL
    )
    """,
    20: """
    -- Where the station is, as a Maidenhead locator (decision 0171); no row: not told
    CREATE TABLE place (
        only        INTEGER PRIMARY KEY CHECK (only = 1),
        locator     TEXT    NOT NULL
    )
    """,
    21: """
    -- An app that comes with the gateway (decision 0172)
    ALTER TABLE app ADD COLUMN ours INTEGER NOT NULL DEFAULT 0
    """,
    22: """
    -- What the operator puts before and after his callsign (decision 0175); no row: never chosen
    CREATE TABLE callsign_parts (
        only        INTEGER PRIMARY KEY CHECK (only = 1),
        prefix      TEXT    NOT NULL,
        suffix      TEXT    NOT NULL
    )
    """,
    23: """
    -- What an app keeps under names of its own (decision 0176)
    CREATE TABLE app_item (
        app         INTEGER NOT NULL REFERENCES app (id) ON DELETE CASCADE,
        name        TEXT    NOT NULL,
        data        BLOB    NOT NULL,
        PRIMARY KEY (app, name)
    )
    """,
    24: """
    -- The operator confirmed that his system is not tested with a radio (decision 0182); one
    -- row once he has
    CREATE TABLE untested_system (only INTEGER PRIMARY KEY CHECK (only = 1))
    """,
    25: """
    -- Where the newest file of an app is, as the app says, and whether the operator lets the
    -- gateway look there (decision 0181)
    ALTER TABLE app ADD COLUMN address TEXT;
    ALTER TABLE app ADD COLUMN looks INTEGER NOT NULL DEFAULT 0
    """,
}
