<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# 0010 Session frame bodies

- Task: T1.5
- Status: accepted
- Wire impact: none

## Context

T1.5 adds the bodies of the nineteen session-envelope frame types to
`codec/frames.py` and completes validation step 8 of spec 5.4. Decision 0009
set the general line for what the codec rejects; this note records how it
applies to the session frames and the one place where the codec asks for an
ERROR.

## Decisions

1. **Bodies.** One frozen dataclass per type, with the vector field names
   (`probe_id`, `snr_db`, `ref_type`, `record`, `fragment`, `eval_window_100ms`,
   ...). RECORD\_ACK entries are four classes, `AckPartial`, `AckReceived`,
   `AckAccepted` and `AckRejected`, so a status can never carry the wrong
   tail; `AckPartial.held()` reads the bitmap. SNR is `int | None`, with
   `None` for the wire value 0x80. `Frame.body` is now the `Body` union, as
   Guide 6.2 planned.
2. **Order of the checks.** `decode_frame` runs the envelope and the body
   together, which suits vectors and tools. The transport needs the spec 5.4
   order (Session ID, DIR and anti-replay before step 8) and needs the header
   to build an ERROR, so it calls `decode_envelope`, then its own steps 6 and
   7, then `decode_body`. Guide 6.2 says so.
3. **The only ERROR from the codec.** Step 8 failures in a session are silent
   discards, as every invalid session vector except one expects. The
   exception is X-CHANNEL-0-001: RECORD\_SINGLE, RECORD\_FRAGMENT or
   RECORD\_CANCEL on channel 0 or 255 raises `DecodeError("7.1", ERROR,
   0x0003)`, because those channels can never carry records whatever the
   session state (spec 7.1). A malformed frame is discarded before its channel
   is looked at, so a broken frame never earns an ERROR.
4. **Channel numbers the codec does not judge.** CHANNEL\_OPEN decodes any
   number, because a number in use or outside the opener's range is answered
   with status 5 (spec 7.1), which needs the channel table. CHANNEL\_OPEN\_REPLY,
   CHANNEL\_CLOSE and RECORD\_ACK entries also decode any number; the transport
   matches them against its channels and records. A DATAGRAM on channel 0 or
   255 is discarded silently, since spec 7.8 discards datagrams for channels
   that are not open and never answers them.
5. **Range checks the codec makes** (rule in brackets): fragment count 2-65535,
   index below count and at least one fragment byte (7.2); 1-16 RECORD\_ACK
   entries, a known status, and a bitmap of 1-32 bytes (7.4); a DATAGRAM
   payload of at least one byte (7.8, the upper bound follows from the MTU in
   step 1); 1-3 QSY candidates and a nonzero transition ID in every QSY frame
   (12.2); callsign length and representation in CALLSIGN\_ID and DISCONNECT
   (4.1); parameters on a CHANNEL\_OPEN\_REPLY whose status is not 0 (7.1).
6. **Checks left to the state machines.** Bitmap bits beyond the fragment
   count (the entry is ignored, R11), which channel is open, whether DATAGRAM
   or QSY was negotiated (decision 0007), the DISCONNECT callsign against the
   session (L06), probe and transition IDs against what was sent, the QSY
   candidate index and timing, and the record-ID window (ERROR 0x0005, 7.2).
7. **Codes kept as numbers.** DISCONNECT and CHANNEL\_CLOSE reasons, channel
   status, ERROR code and offending type, record reject reasons (reserved
   values included) and QSY reject reasons decode whatever their value, by the
   0009 rule that a code is kept when the handling does not depend on knowing
   it.

## Open points for the specification

Settled in spec rev 8 (decision 0011), which supersedes this list where the two differ.

- Spec 7.2 requires at least one fragment byte but says nothing about an empty
  RECORD\_SINGLE. The codec accepts a zero-length record; whether one is
  meaningful is the application profile's question (Pyrsos-IM records are
  never empty).
- Spec 8.6 says ERROR is sent "where section 8.6 requires it", but 8.6 does not
  list the cases. The vectors imply that only an invalid channel (and the
  record-ID window in 7.2) is answered. Spec 8.6 could say so.
- Spec 12.2 calls transition IDs nonzero only where it says the initiator
  chooses them; the codec discards zero in every QSY frame, as X-QSY-TID-001
  does for QSY\_PROPOSE.
