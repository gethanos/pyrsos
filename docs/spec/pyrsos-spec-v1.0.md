<!-- SPDX-License-Identifier: CC-BY-SA-4.0 -->
# Pyrsos Protocol Specification v1.0

1.0 rev 16 · SV1TEU (Athanasios Antonios Georgalas)

Pyrsos v1.0 is the implementation baseline: a decentralized, modem-independent transport for amateur HF radio that offers applications reliable records, unreliable datagrams and logical channels, with Pyrsos Instant Messaging (Pyrsos-IM) as the first application profile. The name is Greek: a *pyrsos* (πυρσός) is a signal torch, the fire beacons with which ancient Greeks relayed messages across long distances. Drafts up to v1.0 rev 4 used the working name HFNET. It supersedes all v0.x drafts; nothing has been deployed, so no backward compatibility is kept and the wire version restarts at `0x01`.

## 1. Status and conventions

**Status.** Ready for implementation since revision 2. Every decision needed to build the core stack is made; nothing in this document is waiting for an answer. The wire format in sections 4 to 8, 10 and Appendix A is a public interoperability freeze since revision 10: two independent codecs, the reference codec and a second written from this document alone, reproduce the full vector file (section 14.1). Any change visible on the air needs a new wire version through the enhancement process (section 15.3). Clarifications that change no byte on the air, as in revision 10, remain possible. Timer values are simulation defaults until RF measurements replace them. Section 12 (QSY) is an optional extension outside core conformance. The companion **Pyrsos Implementation Guide v1.0** defines the code-level interfaces, technology stack and task plan; this document stays the only normative source for anything on the wire.

**Scope.** This document specifies:

- the Pyrsos transport: discovery, sessions, channels, reliable records, datagrams, flow control, liveness and recovery;
- the requirements every modem/link profile and modem adapter must meet;
- the Pyrsos-IM application profile;
- the optional QSY extension, the gateway safety rules and the conformance suite.

It does not define a waveform, a modem, routing, relaying, store-and-forward, group messaging, voice or encryption.

**Requirements language.** MUST, MUST NOT, SHOULD, SHOULD NOT and MAY are used as in RFC 2119 and RFC 8174, and only when written in capitals.

**Conventions.**

- All multi-byte integers are unsigned and big-endian unless a field says otherwise.
- Bit 0 is the least significant bit of a byte.
- Sizes are in bytes. "0x" marks hexadecimal.
- Reserved fields and bits MUST be sent as zero. A receiver MUST reject a frame with a nonzero reserved bit unless a negotiated extension assigns it (section 5.6).
- Sequence numbers, record IDs and transaction IDs use 16-bit serial-number arithmetic: `a` is newer than `b` when `0 < (a - b) mod 65536 < 32768`.
- "Discard" means drop without any response. "Reject" means drop and, where a section says so, send the named error or reject frame.
- "Simulation default" marks a value to be replaced after RF measurement. Implementations MUST make it configurable.

**Terms.**

| Term | Meaning |
| --- | --- |
| Station | One amateur station identified by a canonical callsign |
| Initiator / responder | The station that sent / accepted the SESSION\_REQUEST |
| Frame | One Pyrsos protocol data unit, delimited by the link profile |
| Burst | One or more frames sent in a single transmission (one PTT period) |
| MTU | Largest Pyrsos frame the session's link profile carries in every mode |
| Channel | A logical stream inside a session, bound to one application profile |
| Record | An application data unit delivered reliably, whole or not at all |
| Datagram | An application data unit sent once, with no delivery guarantee |
| Robust mode | The link profile's most robust transmission mode, always available for control |
| Gateway | The runtime that hosts the transport, adapters, radio control and safety controls; not a protocol layer |

## 2. Goals, principles and non-goals

Pyrsos is an open, reusable radio transport; instant messaging is its first workload, not its purpose. Every design choice below is judged against interoperability, airtime cost and bounded behaviour under HF fading.

**Goals**

1. Work today with existing open modems behind adapters, and later with independently developed or Pyrsos-native modems, without changing applications.
2. Give every application the same transport services (reliable records, datagrams, channels, flow control) so no application reimplements fragmentation or retransmission.
3. Behave predictably on HF: half-duplex, fading, asymmetric paths, collisions, long and variable delay.
4. Be implementable from this text and its vectors alone, in any language, without the reference implementation.
5. Stay open: specification, registries, vectors and reference code are public and freely licensed (section 15).

**Principles**

| Principle | Consequence in this spec |
| --- | --- |
| Every byte costs airtime | Compact binary frames; no length fields the link already provides; single-fragment records have a short header |
| Every turnaround costs seconds | Implicit confirmations, ACK aggregation, a POLL bit to hand over the channel, channels opened inside session setup |
| Bounded everything | Every retry, timer, buffer, window and recovery attempt has a limit |
| No hidden ordering dependency | Transport sequence numbers detect duplicates and stale frames only; nothing waits for a missing sequence number |
| One decider per decision | Glare and rate control are resolved by fixed roles or a fixed tie-break, never by negotiation loops |
| Negotiate before use | A receiver never meets a frame type, TLV or flag it did not agree to; unknown things are safely ignored or rejected |
| Identity is not authentication | A callsign addresses a station; nothing in v1 proves who sent a frame |
| Operator and gateway control RF | Protocol code requests transmissions; only the gateway transmit controller keys PTT |

**Non-goals for v1.** Mesh routing, relaying, store-and-forward, group messaging, file transfer, voice, encryption, authentication, and a custom waveform. The record and channel design deliberately leaves room for file transfer and store-and-forward as future application profiles without changing the transport.

## 3. Architecture and layer contracts

Pyrsos has three protocol layers with strict ownership: applications own meaning, the transport owns delivery, and the link profile owns the air. Dependencies run downward only; a lower layer reports capabilities and events upward but never calls application code or interprets application payloads.

### 3.1 Layers

| Layer | Owns | Must not own |
| --- | --- | --- |
| Application profile (Pyrsos-IM first) | Payload format and meaning, application IDs, durable acceptance, receipts, user-facing state | Fragmentation, retransmission, sessions, radio, modem, PTT |
| Pyrsos transport | Discovery, presence, sessions, channels, reliable records, datagrams, duplicate and stale-frame detection, flow control, scheduling, liveness, recovery, QSY coordination | Modulation, FEC, link ARQ internals, audio, PTT |
| Modem/link profile and adapter | Waveform, synchronization, FEC, burst framing, frame delimiting, link ARQ, link ACKs, half-duplex turn timing, rate adaptation, soft combining, link metrics | Application meaning, record delivery, sessions |

The gateway wraps these layers. It hosts the application API, the transport state machines, the adapters, radio control, persistence and the transmit controller (section 13.3). It is not a fourth protocol layer.

### 3.2 Transport services

An application opens a channel bound to its application profile and then uses:

- **Reliable records.** A bounded byte string delivered whole or reported failed. The transport fragments, retransmits selectively, reassembles, suppresses duplicates and applies flow control. Completion is reported only after the receiving application accepts the record (section 7.5).
- **Datagrams.** One frame, sent once, deduplicated, never retransmitted by the transport. For telemetry and time-sensitive data. Requires transport capability bit 1.

Reliable byte streams are a reserved future service, to be layered on records without changing the wire format of this version.

### 3.3 Two reliability layers, kept apart

|  | Link ARQ | Record ARQ |
| --- | --- | --- |
| Owner | Link profile or modem | Pyrsos transport |
| Unit | An encoded Pyrsos frame | A record fragment |
| Retransmission | Identical frame bytes, same transport sequence number | Same channel, record ID, fragment index, count and bytes; new frame, new sequence number |
| Confirms | Frame reached the peer modem | Fragment held (PARTIAL), record complete (RECEIVED), application committed (ACCEPTED) |

A link ACK never implies record delivery. Record ARQ MUST NOT retransmit a fragment while the link layer is still retrying the frame that carries it; the adapter reports link completion or exhaustion first (section 3.5).

### 3.4 Link profiles

A link profile is the complete over-the-air definition of how Pyrsos frames are carried: waveform, modes, framing, link ARQ and timing. Two stations interoperate only if both implement the same profile ID and version; sharing an adapter API does not make different waveforms decodable. Section 11 lists what every profile MUST define.

### 3.5 Modem adapter contract

The adapter is the local, asynchronous boundary between the transport and one modem implementation. Its transport (sockets, serial, shared memory, SDR API) is an implementation choice and not part of the wire protocol. Behaviour and timing semantics are normative.

An adapter MUST provide:

1. **Version and capabilities.** Adapter API version; supported link profiles and versions; MTU; modes; native link ARQ; soft combining; timing capabilities (section 3.6); metric support.
2. **Exact frame boundaries.** Each receive event delivers exactly one complete Pyrsos frame or an explicit decode failure. Stream-oriented modems MUST be normalized by the adapter without merging or splitting frames.
3. **Transmit jobs with a lifecycle.** Each submitted burst gets a unique job ID and reports these distinct events in order, omitting only those the modem cannot observe: `accepted`, `queued`, `ptt_on`, `tx_started`, `tx_completed`, `link_acked` (native ARQ only), and exactly one terminal event of `completed`, `failed` or `cancelled`. Command acceptance is never evidence of transmission. `tx_completed` is local and never evidence of remote delivery.
4. **Backpressure.** A declared maximum queue depth, current depth on request, and refusal (not silent drop) when full.
5. **Cancellation.** Cancel a queued job with a defined result; cancelling an on-air job reports whether any bytes were transmitted.
6. **Health.** `ready`, `busy`, `degraded`, `restarting` and `failed` events, with a defined error category on failure (`config`, `device`, `modem`, `timeout`, `internal`). `busy` and `ready` report the adapter's channel assessment: each carries the time it was made, in the adapter's declared clock domain (3.6), and a stale or unavailable assessment means unknown, never clear. An adapter without channel sensing declares so in its capabilities, and the transport then treats the channel as unknown. `degraded` means the adapter still transmits and receives valid Pyrsos bursts, but one or more of its capabilities is reduced; the event names each with an identifier from a defined set (`snr_reporting`, `busy_detection`, `rate_control`, `timing_accuracy`). An adapter that cannot guarantee valid modem output or reception reports `failed`, never `degraded`. A reduced capability is never assumed to be still available: in particular, busy detection lost leaves the channel assessment unknown, and the channel-access rules (6.2) decide what that permits. A busy detector reports every change, so its latest assessment holds until the next one, or until the adapter reports `restarting` or `failed`, which leaves the channel unknown; an assessment made before one already received is late and is ignored.
7. **Metrics.** The model in section 11.6, each value with its measurement age.
8. **No PTT path.** The adapter MUST NOT expose PTT or raw RF control to the transport, applications or API clients. Keying is requested through the gateway transmit controller only.

### 3.6 Timing-quality contract

Adapters declare which events they timestamp (waveform end, audio-buffer end, TNC command completion, decoded-frame notification), on which monotonic clock, and the uncertainty bound of each in milliseconds, measured or estimated. Relative uncertainty between two stations is the sum of both endpoint bounds. Features that depend on timing (QSY rendezvous) are enabled only when the declared worst-case relative uncertainty is within the configured bound (simulation default 2 s); ordinary sessions never depend on it.

## 4. Identity, encoding and integrity

Stations are addressed by callsign, sessions by a 32-bit ID built from two locally unique random halves, and every frame is checked by CRC-32C and a per-direction anti-replay window. None of these authenticate a sender.

### 4.1 Callsigns

**Wire representation.** A canonical callsign is 1 to 12 characters from `A`-`Z`, `0`-`9` and `/`, uppercase ASCII. It MUST NOT start or end with `/` or contain `//`. Prefixes and suffixes are part of the identity: `SV1TEU`, `SV1TEU/P` and `DL/SV1TEU` are three stations. Callsigns are carried length-prefixed (1 byte) with no packing.

**Syntax policy.** Whether a string is a plausible amateur callsign is a separate, configurable local check. The wire format does not depend on any national rule.

**Ordering.** Where this spec compares callsigns (glare, tie-breaks), it compares the canonical ASCII bytes left to right; if one is a prefix of the other, the shorter is lower. `QD1ABC` < `SV1TEU`; `QS1` < `QS1A`.

### 4.2 Session ID

The 32-bit Session ID is the concatenation `initiator_half (16) || responder_half (16)`.

- The initiator picks `initiator_half` at random, nonzero, and distinct from the initiator half of every session it currently has open.
- The responder picks `responder_half` the same way among its own open sessions.
- Neither station MAY reuse a half for the same peer within the stale-frame horizon (simulation default 24 h). A station MUST keep the halves it used within that horizon across restarts (13.4); one that cannot MUST NOT open or accept sessions until the horizon has passed since it started.

This makes the full ID unique among open sessions at both stations without any collision check, and makes a delayed frame from an earlier session between the same pair match the new session with probability about 2^-32. It replaces the v0.5.2 pair tag and handle and removes the pair-tag-collision reject reason.

A Session ID binds frames to a session; it is not a secret and not authentication. Handlers additionally check state, direction and transaction IDs before acting.

### 4.3 CRC-32C

Every frame ends with a 4-byte CRC-32C computed over all preceding bytes of the frame, from the Version byte onward.

| Parameter | Value |
| --- | --- |
| Algorithm | CRC-32C (Castagnoli) |
| Reflected polynomial | `0x82F63B78` |
| Initial value | `0xFFFFFFFF` |
| Input and output reflection | True |
| Final XOR | `0xFFFFFFFF` |
| Check value of ASCII `123456789` | `0xE3069283` |

A frame with a bad CRC is discarded. The CRC detects accidental corruption only.

### 4.4 Sequence numbers and the anti-replay window

Each frame carries a 16-bit sequence number. There are two sequence spaces:

| Space | Scope | Start |
| --- | --- | --- |
| Discovery | One per source station, shared by all discovery-envelope frames it sends | Random at first, then where the last run left off; receiver state expires after the discovery idle limit |
| Session | One per session per direction | 0 |

Sequence numbers exist to discard duplicates and stale frames. They impose no delivery order: a receiver MUST NOT hold a valid frame back because an earlier sequence number is missing. This removes the v0.5.2 deadlock in which a permanently lost frame blocked every later frame, including the record retransmission that would have repaired it.

**Receive algorithm** (per session direction; window size W from the link profile, 32 to 1024, simulation default 64). State: `highest` (newest accepted sequence) and a W-bit bitmap of recently accepted sequences. On a frame that passed CRC and envelope validation:

1. If no frame has been accepted yet in this direction, accept it, set `highest = seq`.
2. Else let `d = (seq - highest) mod 65536`.
3. If `0 < d < 32768`: newer. Accept, shift the bitmap by `d`, set `highest = seq`.
4. Else if `d == 0`, or `65536 - d < W` and the bitmap bit for `seq` is set: duplicate. Do not process the payload again; perform only the mandatory duplicate response (section 9.3).
5. Else if `65536 - d < W`: older but new. Accept and set its bit.
6. Else: stale. Discard.

The discovery space uses the same algorithm per source callsign. A receiver drops its state for a source when it has accepted no discovery-envelope frame from that source for the discovery idle limit (simulation default 120 s). A station SHOULD keep its discovery sequence in durable storage and go on after a restart from a number it has not used yet, not far beyond the last one; a receiver then takes its next frame for a newer one, however short the time in between. A station that ran before and cannot go on starts at random, and MUST NOT send discovery-envelope frames during the first discovery idle limit after it starts, since its start may look older than its previous sequence. Together these rules mean a restarted station is never judged stale. The limit only has to outlast link retransmissions and delivery delays, not presence, which is tracked separately (6.2).

**Sender rules.** A link-layer retransmission repeats the identical frame bytes, sequence number included. Every newly built frame, including a record-level retransmission, takes the next sequence number. A sender MUST NOT send different frame bytes under a sequence number already used in that direction.

## 5. Frame envelopes and registries

There are two envelopes: the discovery envelope carries both callsigns and is used before a session exists or when it may be lost; the session envelope carries a 4-byte Session ID and costs 13 bytes. The frame type decides the envelope. No envelope carries a payload length, because the link profile delimits frames exactly (section 11.1).

### 5.1 Discovery envelope

| Field | Size |
| --- | --: |
| Version (`0x01`) | 1 |
| Type (`0x01`-`0x1F`) | 1 |
| Flags (all reserved, zero) | 1 |
| Sequence (discovery space) | 2 |
| Source length (1-12) | 1 |
| Destination length (0 = broadcast, else 1-12) | 1 |
| Source callsign | variable |
| Destination callsign | variable |
| Payload | rest |
| CRC-32C | 4 |

Overhead is `11 + source_length + destination_length` bytes. Broadcast is allowed only for BEACON.

### 5.2 Session envelope

| Field | Size |
| --- | --: |
| Version (`0x01`) | 1 |
| Type (`0x20`-`0xFF`) | 1 |
| Flags | 1 |
| Session ID | 4 |
| Sequence (session space, this direction) | 2 |
| Payload | rest |
| CRC-32C | 4 |

Overhead is 13 bytes.

### 5.3 Flags

| Bit | Session envelope | Discovery envelope |
| --: | --- | --- |
| 0 | DIR: 0 = sent by initiator, 1 = sent by responder | Reserved |
| 1 | POLL: last frame of the sender's burst; the receiver SHOULD answer, starting with any due RECORD\_ACK, at the next turnaround | Reserved |
| 2 | PACKED: the bytes are of a packed record (7.2). On RECORD\_SINGLE and RECORD\_FRAGMENT only, and only where capability bit 3 is in effect (5.6); otherwise reserved | Reserved |
| 3-7 | Reserved | Reserved |

DIR MUST equal the peer's role for this session; a mismatch is discarded. POLL gives half-duplex turn-taking a generic hint; the link profile still owns turnaround timing.

### 5.4 Validation order

Before allocating any payload or reassembly memory, a receiver MUST, in order:

1. Check the frame length is at least the fixed envelope plus CRC, and at most the session MTU (or the link profile's discovery maximum).
2. Verify the CRC. Bad CRC: discard.
3. Check Version. Unknown version: discard silently.
4. Check the type is known for the envelope range and negotiated if it needs negotiation. Unknown type: discard.
5. Check reserved flag bits. Set: discard.
6. Discovery: validate callsign lengths and representation, and that the destination is this station or broadcast. Session: look up the Session ID among open sessions, then check DIR. Unknown ID or wrong DIR: discard.
7. Apply the anti-replay window (section 4.4).
8. Parse the payload with exact length checks for the type, and check every field against the range its table states, except the SESSION\_ACCEPT fields the initiator verifies (6.4). Truncated, overlong or trailing bytes, or a field out of range: discard, or send ERROR where section 8.6 requires it.

**Unassigned values.** A receiver keeps going on an unassigned value whenever its handling does not depend on the exact value, and rejects the frame (step 8) only where it cannot act without knowing it:

- read as the generic value: SESSION\_REJECT reason (as 0, unspecified), channel status (as a refusal), DISCONNECT, DISCONNECT\_ACK and CHANNEL\_CLOSE reason (as 0, normal), QSY\_REJECT reason (as 0); BEACON status follows 6.1;
- kept and reported unchanged: ERROR code and offending type, record reject reasons (retryable only with bit 7 set, 7.4);
- frame invalid: RESUME cause and RESUME\_ACK status (8.3), RECORD\_ACK entry status (7.4).

### 5.5 Frame types

| Value | Type | Envelope | Section |
| --: | --- | --- | --- |
| 0x00 | Invalid | - | - |
| 0x01 | BEACON | Discovery | 6.1 |
| 0x02 | SESSION\_REQUEST | Discovery | 6.3 |
| 0x03 | SESSION\_ACCEPT | Discovery | 6.4 |
| 0x04 | SESSION\_REJECT | Discovery | 6.5 |
| 0x05 | RESUME | Discovery | 8.3 |
| 0x06 | RESUME\_ACK | Discovery | 8.3 |
| 0x07-0x1F | Reserved | Discovery | - |
| 0x20 | LINK\_PROBE | Session | 8.1 |
| 0x21 | LINK\_PROBE\_REPLY | Session | 8.1 |
| 0x22 | CALLSIGN\_ID | Session | 8.4 |
| 0x23 | DISCONNECT | Session | 8.5 |
| 0x24 | DISCONNECT\_ACK | Session | 8.5 |
| 0x25 | ERROR | Session | 8.6 |
| 0x26 | CHANNEL\_OPEN | Session | 7.1 |
| 0x27 | CHANNEL\_OPEN\_REPLY | Session | 7.1 |
| 0x28 | CHANNEL\_CLOSE | Session | 7.1 |
| 0x30 | RECORD\_SINGLE | Session | 7.2 |
| 0x31 | RECORD\_FRAGMENT | Session | 7.2 |
| 0x32 | RECORD\_ACK | Session | 7.4 |
| 0x33 | RECORD\_CANCEL | Session | 7.6 |
| 0x34 | DATAGRAM | Session | 7.8 |
| 0x40-0x44 | QSY\_PROPOSE, QSY\_ACCEPT, QSY\_REJECT, QSY\_COMMIT, QSY\_COMMIT\_ACK | Session | 12 |
| 0xF0-0xFF | Experimental | Session | Local only |

All other values are reserved. A future frame type MUST be gated by a negotiated capability or version, so a receiver never needs a "critical frame" rule.

### 5.6 Transport capability bits (16 bits)

| Bit | Capability |
| --: | --- |
| 0 | QSY extension (section 12) |
| 1 | Datagram service |
| 2 | Synchronized UTC available |
| 3 | Packed records (7.2) |
| 4-15 | Reserved, zero |

A capability is in effect only when both stations set it in SESSION\_REQUEST and SESSION\_ACCEPT. Senders set reserved bits to zero and receivers ignore them, so a bit defined later is never in effect with a station that predates it. Link capabilities (native ARQ, soft combining, adaptive rate) belong to the link profile definition, and application capabilities to channel parameters; they never use these bits.

### 5.7 TLV extensions

BEACON, SESSION\_REQUEST, SESSION\_ACCEPT, CHANNEL\_OPEN and CHANNEL\_OPEN\_REPLY end with zero or more TLVs, and so does each per-channel parameter block in session setup (6.3, 6.4): Type (1), Length (1), Value. Bit 7 of Type marks a critical TLV; the low 7 bits are the base type. An unknown optional TLV is skipped; an unknown critical TLV rejects the frame. TLVs MUST exactly fill the remaining payload.

A base type is known only where the "Allowed in" column lists it; anywhere else it is unknown. A known TLV with an invalid value rejects the frame whether or not it is critical. A TLV may appear more than once in a list: repeated Link profiles or Application profiles TLVs add to one list, and if the Maidenhead locator appears more than once the first is used.

Application-profile parameters (0x10-0x3F) are read by the channel's application profile, not by the transport. A critical parameter that the profile does not understand refuses the channel, not the frame: a CHANNEL\_OPEN or channel request gets status 2 (unsupported version), and a reply or accepted channel result makes the opener close the channel (CHANNEL\_CLOSE reason 1).

| Base | Name | Value | Allowed in |
| --: | --- | --- | --- |
| 0x01 | Maidenhead locator | ASCII, 4/6/8/10 chars, uppercase, standard ranges (fields A-R, squares 0-9, subsquares A-X, then alternating 0-9 and A-X) | BEACON |
| 0x02 | Link profiles | n x (profile ID 2, version 1) | BEACON (mandatory, at least one profile) |
| 0x03 | Application profiles | n x (profile ID 2, version 1) | BEACON |
| 0x10-0x3F | Application-profile parameters | Defined by the application profile | Per-channel parameter blocks, CHANNEL\_OPEN, CHANNEL\_OPEN\_REPLY |
| 0x40-0x6F | Reserved | - | - |
| 0x70-0x7F | Experimental | - | Local only |

### 5.8 Profile registries

Link profiles and application profiles are each named by a 16-bit ID plus an 8-bit version. A version is an incompatible revision; compatible additions use TLVs or capabilities instead.

| ID range | Link profiles | Application profiles |
| --- | --- | --- |
| `0x0000` | Invalid | Invalid |
| `0x0001`-`0x00FF` | Interoperable, assigned after modem evaluation | `0x0001` = Pyrsos-IM; rest interoperable |
| `0x0100`-`0x7FFF` | Registered | Registered |
| `0x8000`-`0xFFFF` | Experimental, no interoperability claim | Experimental |

Channel profile IDs (16 bits) name locally configured sets of operating settings, such as dial frequency, bandwidth and link profile. They describe a way to operate and restrict nobody. An ID received from another station is no authorization to transmit: only the station's own operator gives that (13.3).

### 5.9 Error codes

| Code | Meaning |
| --- | --- |
| 0x0001 | Malformed frame |
| 0x0002 | Unsupported feature |
| 0x0003 | Invalid channel |
| 0x0004 | Invalid state |
| 0x0005 | Invalid record |
| 0x0006 | Resource unavailable |
| 0x0007 | Radio unavailable |
| 0x0008 | Modem unavailable |
| 0x0009 | Timeout |
| 0x000A | Invalid frequency |
| 0x000B | Invalid profile |
| 0x000C | Flow-control violation |

## 6. Discovery and session establishment

A session is set up in two frames: SESSION\_REQUEST offers link profiles and opens the first channels, SESSION\_ACCEPT picks one profile and answers each channel, and the initiator's first session frame implicitly confirms. There is no separate link-ready handshake when the stations stay on the same channel.

### 6.1 BEACON (0x01, broadcast)

| Field | Size |
| --- | --: |
| Station status (0 available, 1 busy, 2 away, 3 unavailable) | 1 |
| Transport capabilities | 2 |
| Presence TTL, seconds (nonzero) | 2 |
| Channel profile | 2 |
| TLVs; Link profiles TLVs (0x02) MUST list at least one profile | rest |

Unknown status values display as unavailable. Status is advisory and may be stale: a busy beacon does not forbid a SESSION\_REQUEST, and an available beacon does not promise acceptance.

### 6.2 Presence and channel access

Each station uses one discovery channel at a time, on a frequency its operator selects and may change at any time. A band may have a default calling frequency, where stations that know nothing of each other can meet; it restricts nobody, and groups may agree on others. Automatic multi-channel scanning is not part of v1.

**Presence** is derived, never declared: Recent (a valid frame from the station within its TTL), Stale (TTL exceeded), Expired (retention exceeded). Any valid frame, not only a beacon, refreshes presence. Only a completed two-way exchange marks a station Reachable.

**Beacon interval.** With N estimated stations, measured beacon airtime T\_b and target occupancy C (simulation default 5%), the mean interval is `T_i >= N x T_b / C`, randomized by plus or minus 25%, and `TTL >= 2.5 x T_i`. T\_b is measured on the real link profile.

**Channel access.** Before any transmission on a shared channel the gateway listens for a configurable minimum period, uses modem busy detection where available, and applies randomized backoff. Repeated discovery-envelope attempts (SESSION\_REQUEST, RESUME) use binary exponential backoff with full jitter, capped (simulation defaults: base 3 s, cap 60 s). Channel assessment is advisory; HF hidden terminals mean a quiet channel here may be busy at the peer, and nothing reserves a channel. Channel access reduces collisions but cannot prevent them: two stations that start within each other's propagation delay collide, and random backoff makes a long run of collisions rare without excluding it. Waiting for a busy channel is bounded: if the channel stays busy for the maximum deferral (simulation default 30 s), the attempt counts as a failed try under the backoff above and the operator is told the channel is busy. A station never transmits because it has waited long enough.

### 6.3 SESSION\_REQUEST (0x02)

| Field | Size |
| --- | --: |
| Request ID (nonzero) | 2 |
| Initiator half of Session ID (nonzero) | 2 |
| Transport capabilities | 2 |
| Maximum record size this station will receive, bytes | 4 |
| Initial receive credit, fragments | 2 |
| Link offer count (1-8) | 1 |
| Link offers: profile ID (2), version (1), in preference order | 3 each |
| Channel count (0-8) | 1 |
| Channel requests: application profile ID (2), version (1), parameter length (1), parameter TLVs (the initiator's own values) | 4 + length each |
| Session TLVs (none defined in v1) | rest |

The requested channels are numbered 1, 2, 3 ... in request order. Request IDs are chosen at random per new request and reused unchanged on retries of that request. An initiator MUST NOT use a Request ID toward the same peer again while the session it opened lives, nor within 240 s after that session closes, twice the time a responder keeps a closed transaction (6.7): the peer would take the new request for a duplicate of the old one and answer it from its cache, or not at all.

### 6.4 SESSION\_ACCEPT (0x03)

| Field | Size |
| --- | --: |
| Request ID (echo) | 2 |
| Session ID (initiator half echoed, responder half chosen, nonzero) | 4 |
| Negotiated transport capabilities (subset of both) | 2 |
| Maximum record size this station will receive | 4 |
| Initial receive credit | 2 |
| Selected link profile ID (2) and version (1) | 3 |
| Channel count (equals request) | 1 |
| Channel results, in request order: status (1, codes in 7.1), parameter length (1), parameter TLVs (the responder's own values; empty unless status 0) | 2 + length each |
| Session TLVs (none defined in v1) | rest |

Parameter TLVs always describe the sending station's own limits for that channel (for example the largest text it will receive). Each station MUST respect the peer's values when sending. A channel result with a nonzero status and a nonzero parameter length makes the frame invalid; it is discarded.

**Negotiation rules.**

- The responder selects the first offer, in the initiator's order, that it supports in exactly that version. It MUST NOT pick a profile that was not offered.
- The responder answers every requested channel; accepting the session while rejecting some or all channels is valid.
- The initiator MUST verify the echoed Request ID and initiator half, that the responder half is nonzero, that the profile was offered, that capabilities are a subset, and that the channel count matches. On any mismatch it treats the session as failed, sends nothing on the session, and reports "unsupported feature".
- Both stations transmit session-envelope frames in the link profile's robust mode until the profile's rate procedure moves a direction upward.

### 6.5 SESSION\_REJECT (0x04)

| Field | Size |
| --- | --: |
| Request ID | 2 |
| Reason | 1 |
| Retry after, seconds (0 = do not retry automatically) | 2 |

| Reason | Meaning |
| --: | --- |
| 0 | Unspecified |
| 1 | Busy |
| 2 | No common link profile |
| 3 | Unsupported capability combination |
| 4 | Operator declined or did not answer |
| 5 | Invalid request |
| 6 | Radio or channel unavailable |
| 7 | Resource limit |
| 8 | Policy (station not permitted) |

An unassigned reason is read as 0. A station that cannot take a request MUST answer with SESSION\_REJECT rather than stay silent. Unsupported versions are discarded silently because no common format exists to answer in.

### 6.6 Confirmation

On a valid SESSION\_ACCEPT the initiator enters CONNECTED and MUST send a session frame within one turnaround: queued record data, or a LINK\_PROBE with POLL if it has none. The responder enters CONNECTED on the first valid session frame from the initiator. If SESSION\_ACCEPT is lost, the initiator's retried request (same Request ID) makes the responder resend the cached ACCEPT.

### 6.7 Duplicates and glare

**Duplicates.** A SESSION\_REQUEST with the same source, destination and Request ID as one already answered causes the cached ACCEPT or REJECT to be resent, without allocating anything. The cache lives for the ACCEPTED idle limit.

**Glare.** If a station in REQUEST\_SENT toward a peer receives a SESSION\_REQUEST from that same peer:

1. The station with the lower callsign (section 4.1) keeps its own request and discards the incoming one.
2. The higher station cancels its own request and processes the incoming one as if newly received, auto-accepting it when its operator already asked for this session.

The tie-break helps only when both requests are heard; simultaneous transmissions that collide are resolved by the randomized backoff in 6.2.

## 7. Transport services: channels, records, datagrams

Applications send bounded records on numbered channels; the transport fragments to the session MTU, acknowledges selectively, retransmits only what is missing, limits the sender with receiver credit, and reports a record complete only when the receiving application has accepted it.

### 7.1 Channels

A channel is a logical stream inside a session, bound to one application profile and version for its lifetime. Channel 0 is reserved for transport control and carries no application data; 255 is reserved.

| Channel numbers | Opened by |
| --- | --- |
| 1-127 | Initiator (session setup assigns 1 upward) |
| 128-254 | Responder |

Split ranges mean both stations can open channels at once without glare.

**CHANNEL\_OPEN (0x26):** Channel (1), application profile ID (2), version (1), parameter TLVs (opener's values). **CHANNEL\_OPEN\_REPLY (0x27):** Channel (1), status (1), parameter TLVs (replier's values; empty unless status 0). **CHANNEL\_CLOSE (0x28):** Channel (1), reason (1: 0 normal, 1 application error, 2 resource limit, 3 session closing); the peer answers with CHANNEL\_CLOSE for the same channel, duplicates are harmless, and retries are bounded (simulation default 3).

| Status | Meaning |
| --: | --- |
| 0 | Accepted |
| 1 | Unsupported application profile |
| 2 | Unsupported version |
| 3 | Resource limit |
| 4 | Declined by policy or operator |
| 5 | Channel number in use or out of range |

An unassigned status is a refusal. A CHANNEL\_OPEN\_REPLY with a nonzero status and parameter bytes is invalid and discarded. A CHANNEL\_OPEN for channel 0, 255 or a number outside the opener's range gets status 5. A record frame (RECORD\_SINGLE, RECORD\_FRAGMENT, RECORD\_CANCEL) on channel 0 or 255 that is otherwise valid is answered with ERROR 0x0003 (8.6); a malformed one is discarded like any other invalid frame (5.4). A DATAGRAM on channel 0 or 255 is discarded without ERROR.

A duplicate CHANNEL\_OPEN for an open channel with the same profile resends the cached reply; a duplicate of a refused one gets the same refusal for 120 s. When a channel closes, every record on it not yet decided ends. At the receiver, an incomplete record, or a complete one still waiting for the application, ends REJECTED (reason 0x03), and the application is told it was withdrawn; a record the application already accepted stays ACCEPTED, because a close never undoes an acceptance. At the sender, a record of which nothing reached the modem ends REJECTED 0x03; one with any part on the air, or with the modem and its outcome not yet known, ends with delivery unknown, because the receiver may have accepted it. Nothing more of a closed channel goes out: its record data, datagrams and acknowledgements still waiting are dropped, and a channel's OPEN or CLOSE still waiting once its exchange completed is dropped too. A new channel on a number starts with record IDs from 0 and no history of the old one. A station SHOULD NOT reuse a channel number it closed for a quarantine period (simulation default 600 s), so late frames of the old channel are never taken for the new one, and a station refuses a CHANNEL\_OPEN for a number it closed within that period.

### 7.2 Record data frames

Record IDs are 16-bit, per channel and per direction, starting at 0 and incrementing by one per new record. A sender MUST NOT have more than 256 records outstanding on a channel, and MUST NOT reuse an ID that is outstanding or within the last 256 completed IDs. A fresh Session ID per session makes reuse across sessions harmless.

**RECORD\_SINGLE (0x30)** carries a whole record in one frame:

| Field | Size |
| --- | --: |
| Channel | 1 |
| Record ID | 2 |
| Record bytes (at least 1) | rest |

**RECORD\_FRAGMENT (0x31)** carries one fragment of a longer record:

| Field | Size |
| --- | --: |
| Channel | 1 |
| Record ID | 2 |
| Fragment index (0 to count - 1) | 2 |
| Fragment count (2-65535) | 2 |
| Fragment bytes (at least 1) | rest |

Rules:

- Fragment bytes are immutable for a given (channel, record ID, index). A copy with different bytes, or a different count, rejects the record (reason 0x02).
- Fragments may differ in size. The receiver tracks the running total and rejects the record (reason 0x01) as soon as it exceeds its declared maximum record size.
- A count larger than the declared maximum record size is rejected before any allocation.
- The record is the concatenation of fragments in index order.

**Single or fragmented.** A record whose RECORD\_SINGLE frame fits the session MTU MUST be sent as RECORD\_SINGLE. Any longer record MUST be fragmented, and every fragment except the last SHOULD fill the MTU.

**Receiver record-ID window** (per channel, per direction). The receiver tracks `newest`, the newest record ID seen; the IDs it has seen among the 256 IDs ending at `newest`; its incomplete records; and the completed-ID cache. All comparisons use serial arithmetic (section 1). For a record frame with ID `r`, in this order:

1. If `r` is incomplete: continue reassembly.
2. If `r` is in the completed cache: duplicate; do not redeliver; report its final status in the next RECORD\_ACK.
3. If no record was seen yet on the channel, or `r` is newer than `newest` by 1 to 256: new record; `newest = r`.
4. If `r` is newer than `newest` by more than 256: protocol violation; discard and send ERROR 0x0005.
5. If `r` is older than `newest` by less than 256 and was never seen: new record, which arrived after a newer one; `newest` does not move.
6. Otherwise (older and no longer tracked): stale; discard silently.

Because a sender never has more than 256 records outstanding and uses consecutive IDs, a correct sender never triggers rule 4 or 6 for live data, in whatever order its frames arrive.

**Packed records.** Where capability bit 3 is in effect (5.6), a sender MAY send a record packed: as one raw DEFLATE stream (RFC 1951) of the whole record, without a header, a dictionary or a checksum. It SHOULD do so only when that is shorter than the record, and then decides between RECORD\_SINGLE and fragments by the packed length.

- Every frame with data of a packed record has the flag PACKED (5.3), also when it is sent again. Fragments of one record that differ in it reject the record (reason 0x02).
- The receiver unpacks the record once it has all of it, before the application gets it (7.5). The application does not see that it was packed.
- The declared maximum record size and the reassembly budget (7.3) hold for the record itself. A receiver MUST end unpacking once the record exceeds that size, and rejects it (reason 0x01). One that is not exactly one whole stream, or that unpacks to nothing, is rejected with reason 0x02.
- A station without the capability neither gets nor sends such a record, and everything else is the same with it.

### 7.3 Receiver rules

- Hold at most a configured number of incomplete records per session (simulation default 8) and a fixed total reassembly budget per session (simulation default 256 KiB of fragment bytes). Incomplete records expire after a configured time without progress (simulation default 300 s) and end REJECTED 0x84: the receiver stopped holding their fragments, which is a matter of its resources, not of the sender's deadline, so the sender may send them again.
- An incomplete-record slot is taken when the first fragment of a new multi-fragment record is accepted, and freed when the record completes or ends otherwise; a RECORD\_SINGLE takes none. A complete record's bytes count against the reassembly budget until the application answers (7.5).
- A new multi-fragment record that finds every slot taken is dropped without acknowledgement and without entering the record-ID window, so its retransmission is taken as new once a slot frees. It is not rejected.
- Fragment custody is session-scoped and in memory. If the session ends, incomplete records are discarded and the sender retries in a new session. Only application acceptance (7.5) is durable.
- Keep, per channel, the outcome of at least the 256 most recently completed record IDs, so a retransmission or poll after a lost ACK gets the same final status again.

### 7.4 RECORD\_ACK (0x32)

One RECORD\_ACK can report on several records, so a station answers a whole received burst in one frame.

| Field | Size |
| --- | --: |
| Receive credit, fragments | 2 |
| Entry count (1-16) | 1 |
| Entries | rest |

Entry: Channel (1), Record ID (2), Status (1), then a status-specific tail. An unassigned status makes the frame invalid, because its tail length is unknown.

| Status | Name | Tail | Meaning |
| --: | --- | --- | --- |
| 0 | PARTIAL | Base index (2), bitmap length (1-32) (1), bitmap | Bit k of the bitmap (byte k / 8, bit k mod 8) = fragment base + k is held |
| 1 | RECEIVED | none | All fragments held; waiting for the application |
| 2 | ACCEPTED | none | Application accepted the record (durably, where the profile requires) |
| 3 | REJECTED | Reason (1) | Record will not be delivered |

A set bit means held in this session; a clear bit confirms nothing. The sender accumulates held indexes across all ACKs for the record and never clears one. Bits beyond the fragment count, and unused bits in the last byte, MUST be zero; an entry violating this is ignored. RECORD\_SINGLE records are acknowledged with RECEIVED, ACCEPTED or REJECTED only.

**Reject reasons.** Bit 7 set means retryable: the sender MAY resend the whole record later, under a new record ID.

| Reason | Meaning |
| --- | --- |
| 0x01 | Record exceeds the receiver's maximum size |
| 0x02 | Inconsistent fragments |
| 0x03 | Channel closed |
| 0x84 | Receiver resources exhausted (retryable) |
| 0x05 | Cancelled or expired |
| 0x10-0x3F (or with bit 7) | Defined by the channel's application profile |
| others | Reserved |

**When to acknowledge.** A receiver SHOULD send one aggregated RECORD\_ACK at the end of each received burst that changed record state, and MUST send one when it receives a frame with POLL set that carried record data or a LINK\_PROBE while records are outstanding. It MUST report every record whose status changed since its last ACK, newest change first, splitting across frames only if the MTU requires. A change counts as reported once a RECORD\_ACK carrying the record's current entry has been transmitted.

A RECORD\_ACK answering a LINK\_PROBE reports every unreported change, every incomplete record, every record waiting for the application, and every final status (ACCEPTED or REJECTED) decided within the status-retention period. That period MUST be at least the application timeout (7.5) plus the longest time a sender keeps polling (7.6) (simulation default 300 s). A final status older than that may go unreported; a sender still polling then ends the record "delivery unknown".

### 7.5 Application acceptance

When all fragments are held, the transport hands the record to the channel's application and reports RECEIVED until the application answers:

- **Accept.** The application has taken responsibility for the record. For profiles that require durability (Pyrsos-IM does), the application MUST have committed the record and its duplicate-suppression state atomically to persistent storage first. The transport then reports ACCEPTED.
- **Reject** with a reason. The transport reports REJECTED.

If the application cannot answer within a configured time (simulation default 30 s), the transport reports REJECTED 0x84. This makes "the transport has the bytes" (RECEIVED) and "the application owns them" (ACCEPTED) distinct, observable states.

### 7.6 Sender rules and RECORD\_CANCEL

- After sending fragments, the sender waits for link completion from the adapter, then for a RECORD\_ACK, up to the link profile's ACK timeout. On timeout it resends only fragments not yet held, each in a new frame with a new sequence number, and sets POLL on the last frame of the burst.
- RECEIVED stops fragment retransmission; the sender then waits for ACCEPTED or REJECTED and MAY poll with LINK\_PROBE, at most as many times as it would retry a fragment, with growing waits.
- Retries are bounded per fragment, not per record: a fragment is sent at most 1 + N times without being held (simulation default N = 6). A burst that never left the station (failed or cancelled by the adapter, or dropped after the maximum deferral of 6.2) is not a send: it is queued again and counts against a separate per-fragment limit for local failures (simulation default 6). Either limit, or the record lifetime (application-set expiry or the session end), ends the record with "delivery unknown" if any fragment was ever on the air, otherwise "not sent".
- A sender's ACK wait for a record starts when none of the record's frames is left in its transmit queue, whichever frame carries POLL.
- **Pacing on a shared channel (local behaviour).** Each session's sender keeps a loss estimate L from 0 to 1: an ACK timeout it acts on (resending, or ending the record after its last try) makes it L + (1 - L) / 4; the first RECORD\_ACK entry answering a record's current round makes it 3L / 4. The channel is shared while frames the station decoded from stations it has no session with took at least 1% of the last 300 s on its current frequency; a retune clears what was heard before it (simulation defaults). On a shared channel each delivery ACK wait is the A.4 wait times 1 + 3 x L x U, U uniform from 0 to 1, drawn when the wait starts; otherwise it is the A.4 wait. The retry limits above are unchanged.
- **RECORD\_CANCEL (0x33):** Channel (1), Record ID (2). The sender stops sending the record and withdraws its frames not yet on the air. The receiver discards partial state and answers REJECTED 0x05, or ACCEPTED if the application already accepted it; a record never seen is remembered as REJECTED 0x05, so late fragments of it are never delivered.

### 7.7 Flow control

Every RECORD\_ACK and LINK\_PROBE\_REPLY carries the receiver's current credit: how many new fragments (a RECORD\_SINGLE counts as one) it will accept. The initial credit is exchanged in session setup.

- Credit is an absolute snapshot, not an additive grant. The sender takes the credit of the frame with the newest sequence number; an older frame arriving later does not change the credit, though the entries of an older RECORD\_ACK still count. After each credit update, the sender MAY send at most that many fragments it has never sent before. Retransmissions do not consume credit.
- Credit limits the admission of new data, never the completion or retransmission of records the receiver already admitted. A sender spends credit on its oldest records first.
- **Congestion window (local behaviour).** A sender that acts on an ACK timeout while the channel is shared and its loss estimate (7.6) is at least 0.4 sets a window on new fragments of max(1, floor(min(W, F) / 2)), F being its fragments in flight, at most once per episode: a later timeout shrinks it again only if that record's ACK wait started after the last decrease. Each answered record round adds 1 / W; at the initial credit from session setup the window is removed. While it holds, a fragment never sent before starts only while fewer than floor(W) fragments are in flight (handed out, not yet held, of records not yet RECEIVED), and starts as soon as one fits, including when a record ends without an ACK. Retransmissions are never held back by it, and credit still applies.
- The receiver computes its credit as its free reassembly bytes divided by the largest fragment (MTU minus 20 bytes). When every incomplete-record slot (7.3) is taken, it advertises no more than the fragments its incomplete records still miss. An advertised credit counts from the moment its frame is transmitted.
- Credit 0 means receiver busy. The sender sends no new record data and probes with LINK\_PROBE at backoff until credit reopens.
- The receiver stays authoritative: it MAY drop new fragments beyond the credit it advertised, and a new record it cannot admit (7.3), without acknowledging them.

### 7.8 DATAGRAM (0x34)

Channel (1), payload (rest, 1 to MTU - 14 bytes). Available only with capability bit 1. Datagrams fit in one frame, are sent once, are deduplicated by the anti-replay window, consume no credit and are never acknowledged by the transport. A datagram on channel 0 or 255, or on a channel that is not open, is discarded. Deduplication is not delivery: a datagram can be lost.

### 7.9 Scheduling (local behaviour)

The scheduler is not on the wire, but conforming implementations SHOULD follow it:

- Priority classes, highest first: control (session, ACK, probe, recovery), interactive, normal, bulk. Each channel is assigned a class by its application profile or local policy.
- Within a class, share airtime fairly across channels using estimated airtime, not frame or byte counts (for example deficit round-robin weighted by the current mode's airtime per byte).
- A retransmission belongs to its channel's class and goes before new data of that class; it never overtakes a higher class. The retry limits bound how much retransmission any record makes.
- Piggyback a due RECORD\_ACK on the station's next burst instead of a separate turnaround when one is already scheduled.
- Drop queued records whose application expiry has passed, and send RECORD\_CANCEL if any part was sent.
- When link quality degrades (section 11.6), pause bulk before interactive, and keep control traffic always eligible.

## 8. Liveness, recovery and disconnect

The initiator drives liveness and recovery and the responder answers, so the two stations never compete for the channel to probe each other. A session is preserved through short outages and replaced by a new session when recovery fails or state was lost; application data survives either way because records are retried and Pyrsos-IM deduplicates by message UID.

### 8.1 LINK\_PROBE (0x20) and LINK\_PROBE\_REPLY (0x21)

| Frame | Fields |
| --- | --- |
| LINK\_PROBE | Probe ID (2), transition ID (2, 0 = none), UTC Unix seconds (4, 0 = no synchronized time) |
| LINK\_PROBE\_REPLY | Probe ID (2), transition ID (2), UTC (4), SNR (1, signed dB in 2500 Hz, `0x80` = unknown), receive credit (2) |

LINK\_PROBE is sent with POLL set and is used for keepalive, round-trip and SNR measurement, credit polling after a zero credit, record-status polling, and QSY rendezvous. A duplicate probe gets the cached reply. A reply with an unknown or expired probe ID changes nothing. Signal-strength readings are never reported as SNR without a defined calibration.

### 8.2 Keepalive and silence

- When the session has carried no frame in either direction for the keepalive interval (simulation default 5 min), the initiator sends LINK\_PROBE.
- The initiator declares the link lost after 3 consecutive unanswered probes, or when outstanding records see no valid frame from the responder for the silence timeout (simulation default 3 x keepalive interval, or the link profile's shorter value under traffic).
- The responder declares the link lost when no valid initiator frame arrives for the silence timeout.
- Only valid, non-duplicate session frames refresh the silence timer.

### 8.3 Recovery (RESUME, RESUME\_ACK)

Recovery uses discovery-envelope frames, so they carry both callsigns (useful for identification) and a station that lost its state can still answer.

| Frame | Fields |
| --- | --- |
| RESUME (0x05) | Session ID (4), cause (1: 0 link loss, 1 QSY failure), transition ID (2: 0 if cause 0, the failed transition's nonzero ID if cause 1) |
| RESUME\_ACK (0x06) | Session ID (4), status (1: 0 resumed, 1 unknown session, 2 closing), receive credit (2) |

An unassigned cause or status, or a transition ID that does not fit the cause, makes the frame invalid.

**Initiator (LINK\_RECOVERY).**

1. Stop new record and datagram transmission; keep all record state. The record delivery timers (acknowledgement, final status, cancel, credit) stop too, so an outage spends no retries; each starts afresh on resume. A record's expiry is its application's deadline and keeps running.
2. Ask the link profile to fall back to the robust mode in both directions.
3. Send RESUME, then repeat with exponential backoff and jitter (simulation defaults: first gap 10 s, cap 60 s) within a recovery budget of at most 8 attempts and 180 s.
4. On RESUME\_ACK status 0, or on any valid session frame from the responder other than CALLSIGN\_ID and DISCONNECT: return to CONNECTED, resend LINK\_PROBE with POLL to collect RECORD\_ACK state, then resume sending only what is still missing.
5. On status 1 or 2, or when the budget runs out: close the session and report unconfirmed records to their applications. The application decides whether to open a new session (Pyrsos-IM does, automatically, when configured).

**Responder.**

- On losing the link it stays passive: it sends no data, keeps state and listens on the current channel.
- It answers each valid RESUME for an open session with RESUME\_ACK status 0 (duplicates get the same answer and never restart timers) and returns to CONNECTED.
- It closes when it has heard no valid initiator frame other than RESUME for the passive deadline: the initiator budget plus 2 x the relative timing bound (simulation default 184 s) after it first lost the link.
- A station that receives RESUME for a Session ID it does not hold, for example after a restart, answers RESUME\_ACK status 1 so the initiator can start a new session at once instead of exhausting its budget.

A one-sided loss resolves the same way: if only the responder thinks the link is gone, the next initiator frame returns it to CONNECTED; if only the initiator thinks so, the responder answers RESUME immediately. CALLSIGN\_ID never ends recovery on either side: it identifies a station, and a station sends a final one after its session has closed (8.4). A DISCONNECT received during recovery is answered and closes the session (8.5).

### 8.4 Station identification

Discovery-envelope frames, DISCONNECT and CALLSIGN\_ID carry callsigns in clear ASCII. **CALLSIGN\_ID (0x22):** callsign length (1), callsign; sent at a configurable interval during a session and, where national rules require, at the end of a session even if the link died. The protocol does not assume that a software callsign field satisfies any regulator; the interval and any additional identification method are local configuration.

### 8.5 DISCONNECT (0x23) and DISCONNECT\_ACK (0x24)

| Frame | Fields |
| --- | --- |
| DISCONNECT | Reason (1), callsign length (1), sender's callsign |
| DISCONNECT\_ACK | Reason echoed (1) |

Reasons: 0 normal, 1 operator request, 2 link failure, 3 radio failure, 4 protocol incompatibility, 5 idle timeout, 6 resource limit. The callsign MUST match the sender stored for the session. Either station may disconnect; it resends DISCONNECT up to a bounded count (simulation default 3), then closes regardless. A duplicate DISCONNECT is acknowledged again. After CLOSED a station sends no data on the session and returns to its configured discovery channel.

### 8.6 ERROR (0x25)

| Field | Size |
| --- | --: |
| Error code (5.9) | 2 |
| Offending frame type | 1 |
| Offending sequence number | 2 |

ERROR is sent only in a session, only for a frame that passed CRC and session lookup, and at most once per offending sequence number. An ERROR never triggers an ERROR. Errors are diagnostic: correct behaviour never depends on receiving one.

In v1 exactly two cases require ERROR: an otherwise valid record frame on channel 0 or 255 (0x0003, 7.1) and a record ID too far ahead of the receiver's window (0x0005, 7.2 rule 4). Every other invalid session frame is discarded silently.

## 9. State machines

The core session has six initiator states and six responder states; QSY adds its own states in section 12. Every transition names its trigger, action and next state, every retry is bounded, and every handler for a retransmittable frame is idempotent and checks state and transaction ID, not just the Session ID.

### 9.1 Initiator

| State | Event | Action | Next |
| --- | --- | --- | --- |
| IDLE | Local request | Send SESSION\_REQUEST | REQUEST\_SENT |
| REQUEST\_SENT | Valid SESSION\_ACCEPT | Store Session ID and parameters; send first session frame (6.6) | CONNECTED |
| REQUEST\_SENT | Invalid SESSION\_ACCEPT | Report unsupported feature | CLOSED |
| REQUEST\_SENT | SESSION\_REJECT | Report reason and retry-after | CLOSED |
| REQUEST\_SENT | Timeout, retries left | Backoff (6.2), resend same request | REQUEST\_SENT |
| REQUEST\_SENT | Retry limit (default 4) | Report failure | CLOSED |
| REQUEST\_SENT | Local cancel | Withdraw the request; send nothing; report cancelled. A later SESSION\_ACCEPT matches no request; the responder's idle limit in ACCEPTED (9.2) closes its side | CLOSED |
| REQUEST\_SENT | SESSION\_REQUEST from same peer, this station lower | Discard incoming | REQUEST\_SENT |
| REQUEST\_SENT | SESSION\_REQUEST from same peer, this station higher | Cancel own request; handle incoming as responder | Responder REQUEST\_RECEIVED |
| CONNECTED | Keepalive interval idle | Send LINK\_PROBE (POLL) | CONNECTED |
| CONNECTED | Link lost (8.2) | Suspend data, request robust mode, send RESUME | LINK\_RECOVERY |
| CONNECTED | QSY wanted, capability negotiated | Section 12 | QSY\_PROPOSED |
| CONNECTED | Local disconnect | Send DISCONNECT | DISCONNECTING |
| CONNECTED | DISCONNECT | Send DISCONNECT\_ACK | CLOSED |
| LINK\_RECOVERY | Backoff timer, budget left | Resend RESUME | LINK\_RECOVERY |
| LINK\_RECOVERY | RESUME\_ACK status 0, or valid session frame | Send LINK\_PROBE (POLL); resume missing data | CONNECTED |
| LINK\_RECOVERY | RESUME\_ACK status 1 or 2, or budget exhausted | Report unconfirmed records | CLOSED |
| DISCONNECTING | DISCONNECT\_ACK, or retry limit | Close | CLOSED |

### 9.2 Responder

| State | Event | Action | Next |
| --- | --- | --- | --- |
| IDLE | SESSION\_REQUEST | Validate; apply policy or ask operator | REQUEST\_RECEIVED |
| REQUEST\_RECEIVED | Accepted | Choose responder half; send SESSION\_ACCEPT; cache it | ACCEPTED |
| REQUEST\_RECEIVED | Declined, operator timeout (default 60 s) or cannot serve | Send SESSION\_REJECT; cache it | CLOSED |
| ACCEPTED | Duplicate SESSION\_REQUEST | Resend cached ACCEPT | ACCEPTED |
| ACCEPTED | Valid session frame from initiator | Process it | CONNECTED |
| ACCEPTED | Idle limit (default 120 s) | Close without sending | CLOSED |
| CONNECTED | Link lost (8.2) | Stop data; keep state; listen | LINK\_RECOVERY |
| CONNECTED | RESUME for this session | Send RESUME\_ACK 0 | CONNECTED |
| CONNECTED | Local disconnect | Send DISCONNECT | DISCONNECTING |
| CONNECTED | DISCONNECT | Send DISCONNECT\_ACK | CLOSED |
| LINK\_RECOVERY | Valid RESUME | Send RESUME\_ACK 0 | CONNECTED |
| LINK\_RECOVERY | Other valid initiator session frame | Process it | CONNECTED |
| LINK\_RECOVERY | Passive deadline (8.3) | Close | CLOSED |
| DISCONNECTING | DISCONNECT\_ACK, or retry limit | Close | CLOSED |

In any state, a RESUME for an unknown Session ID is answered with RESUME\_ACK status 1, at most once per 10 s per source.

### 9.3 Mandatory duplicate responses

| Duplicate of | Response |
| --- | --- |
| SESSION\_REQUEST | Cached ACCEPT or REJECT |
| CHANNEL\_OPEN | Cached CHANNEL\_OPEN\_REPLY |
| Record data (frame or fragment) | No redelivery; include the record in the next RECORD\_ACK |
| RECORD\_CANCEL | Current final status |
| LINK\_PROBE | Cached LINK\_PROBE\_REPLY |
| RESUME | Same RESUME\_ACK; no timer restart |
| DISCONNECT | DISCONNECT\_ACK |
| QSY frames | Section 12.4 |
| Anything else | Nothing |

No duplicate frame ever restarts a transaction timer or moves a deadline.

### 9.4 Timer defaults (simulation)

| Timer | Default |
| --- | --- |
| SESSION\_REQUEST retries | 4, exponential backoff base 3 s, cap 60 s, full jitter |
| Operator response (responder) | 60 s |
| ACCEPTED idle limit / request cache | 120 s |
| Keepalive interval | 5 min |
| Silence timeout | 3 x keepalive, or link-profile value under traffic |
| Recovery budget (initiator) | 8 attempts, 180 s, backoff 10 s to 60 s |
| Passive deadline (responder) | Initiator budget + 2 x relative timing bound |
| Application acceptance | 30 s |
| Incomplete record expiry | 300 s |
| Fragment retries | 6 |
| DISCONNECT retries | 3 |
| Stale-frame horizon (Session ID half reuse) | 24 h |
| Relative timing bound | 2 s |
| Discovery idle limit and start-up silence (4.4) | 120 s |
| Maximum channel-access deferral (6.2) | 30 s |
| Reassembly budget per session (7.3) | 256 KiB |

Link-ARQ timers, record ACK timeout and turnaround timing come from the link profile and are distinct counters from those above.

## 10. Pyrsos-IM application profile (ID 0x0001, version 1)

Pyrsos-IM is now a thin profile: one reliable record per message, a 64-bit message UID that survives session changes, and "delivered" meaning the peer committed the message to its durable inbox. Fragmentation, retransmission and flow control come from the transport.

### 10.1 Channel

An Pyrsos-IM channel carries reliable records only, in the interactive scheduling class. One channel per session is normal; a station MAY refuse a second (status 3).

Channel parameter TLV 0x10, Maximum text length: 2 bytes, 1 to 4096, the largest text this station will receive. Each station SHOULD send it in its channel parameters (session setup or CHANNEL\_OPEN / CHANNEL\_OPEN\_REPLY); when absent the value is 4096. A sender MUST NOT send a MESSAGE longer than the peer's value.

### 10.2 Record format

| Field | Size |
| --- | --: |
| IM type | 1 |
| Type-specific body | rest |

**Type 0x01 MESSAGE**

| Field | Size |
| --- | --: |
| Message UID | 8 |
| Created, UTC Unix seconds (0 = unknown) | 4 |
| Text, UTF-8, 1 to maximum text length bytes | rest |

Types 0x02 (read receipt) and up are reserved. A receiver rejects an unknown type with reason 0x11.

**Message UID.** 64 random bits from a cryptographically secure generator, assigned when the user submits the message, persisted before first transmission, and never changed on retry. With random UIDs no coordination between stations is needed and collisions are negligible.

### 10.3 Receiving

On a complete record the receiver:

1. Validates the type, length and UTF-8 (strict: no overlong forms, no surrogates). It SHOULD NOT alter the text; display normalization is a UI concern.
2. Looks up (peer callsign, UID) in its duplicate store. If present, it accepts the record without showing the message again.
3. Otherwise it commits the message and the (peer callsign, UID) entry to persistent storage in one atomic step, then accepts.

Only after step 2 or 3 does the transport report ACCEPTED. Volatile queues, UI callbacks or partial writes never justify acceptance. If the commit fails, the record is rejected with 0x93 (retryable).

Duplicate entries are retained for at least the retention period (open decision; proposed 30 days), and in any case longer than the sender's maximum retry horizon.

**Reject reasons (application range).**

| Reason | Meaning |
| --- | --- |
| 0x10 | Invalid UTF-8 |
| 0x11 | Unknown IM type |
| 0x12 | Text longer than the receiver's maximum |
| 0x13 | Empty text |
| 0x93 | Storage failure (retryable) |

### 10.4 Sending and delivery states

| State | Entered when |
| --- | --- |
| Queued | Submitted and persisted with its UID |
| Sending | First fragment handed to the transport |
| Delivered | Transport reports ACCEPTED |
| Failed | REJECTED without bit 7 and with a reason other than 0x03, or the message's expiry passed |
| Pending retry | REJECTED with bit 7 or with reason 0x03 (channel closed), or delivery unknown (the session or the channel ended first) |

A record cut off by its channel closing (REJECTED 0x03, 7.1) was never judged by the receiving application, so the message is not Failed: the receiver's duplicate store makes a resend safe. A message in Pending retry is sent again, with the same UID, in the current or a later session, until it is Delivered or its expiry (simulation default 24 h) passes. The receiver's duplicate store guarantees it is shown at most once. Ordering for display uses the created time, then arrival order.

Pyrsos-IM makes no claim that a message was read. A read receipt, if added, will be IM type 0x02 under a new channel parameter, not a change to delivery semantics.

## 11. Link profile requirements

A link profile is registered only when it defines every item in this section; the transport depends on these guarantees and on nothing else about the modem.

### 11.1 Framing and MTU

- The profile MUST deliver each Pyrsos frame's exact bytes with exact boundaries. If the waveform uses fixed-size or padded frames, the profile defines its own length or padding scheme below Pyrsos.
- The profile declares a session MTU (minimum 64 bytes) that it can carry in every mode of its rate ladder, natively or by internal segmentation. The MTU is fixed for the life of a session, so record fragments never need re-cutting after a rate change.
- The profile MAY pack several Pyrsos frames into one burst and SHOULD do so in faster modes; this is how throughput scales without enlarging fragments.
- The profile declares a maximum discovery-frame size carried in its robust mode.

### 11.2 Robust mode

Every profile defines a robust mode at least as robust as its most robust data mode. Discovery frames, session control, RECORD\_ACK, LINK\_PROBE, RESUME, QSY frames and all link control (link ACKs, rate changes, rollbacks) use it, or a documented equivalent at least as reliable. The robust mode stays usable whatever data mode is active, and no profile may depend on a high-rate mode to get back to it.

### 11.3 Link ARQ

The profile states whether the modem provides native link ARQ, the profile implements it, or there is none (record ARQ is then the only recovery and jobs never report link\_acked), and defines link ACK format, window, timers, retry limit and backoff. A link retransmission repeats identical Pyrsos frame bytes. The adapter reports per job whether the frame was link-acknowledged, failed after retries, or sent without link ARQ.

Modems that run their own connection-oriented ARQ (ARDOP ARQ mode, for example) may be used: the modem connection carries the session's frames, while discovery frames use the modem's broadcast or FEC mode. The profile documents both mappings.

### 11.4 Half-duplex timing

The profile defines PTT and T/R latency allowances, turnaround guard time, maximum burst duration, ACK timing after a POLL, and the record ACK timeout the transport should use. It accounts for audio pipeline delay, ALC settling, synchronization and decode time.

### 11.5 Adaptive rate (optional)

Rate is chosen per direction by the **receiver** of that direction, because only the receiver measures what arrives. This removes the v0.5.2 need for a simultaneous-proposal tie-break: each direction has exactly one decider. A profile that adapts MUST define:

- an ordered ladder from most robust to fastest, with per-mode modulation and coding, net capacity, occupied bandwidth and frames per burst;
- upshift and downshift criteria with observation windows, hysteresis and a minimum dwell time;
- a rate-change exchange in the robust mode with a transaction ID, current mode, requested mode and an explicit activation point;
- confirmation: the receiver treats the new mode as active only after decoding a valid burst in it, and keeps listening in the previous mode and the robust mode until then;
- bounded retries and rollback to the last mode both sides confirmed; duplicates are idempotent and never move an activation deadline;
- what happens to bursts already queued (drained, cancelled or requeued) when the mode changes.

After link loss or recovery both directions restart from the robust mode. Rate change is never a QSY and never an application message.

### 11.6 Metrics

Adapters report, where available, each with its age in milliseconds and whether it is measured or estimated: SNR (dB in 2500 Hz), decode success and failure counts, current mode and bandwidth, frame error estimate, link retransmission count, effective goodput, and a link quality class.

| Quality class | Scheduler behaviour (local policy, configurable) |
| --- | --- |
| Good | All classes |
| Fair | Bulk throttled |
| Poor | Interactive and control only |
| Very poor | Control and records that fit one frame under a size limit only; fragments and datagrams wait |
| Lost | Suspend data; connected sessions enter recovery (8.3) |

Thresholds are policy, not fixed SNR values.

### 11.7 Soft combining (optional)

If supported, the profile defines the combining context, its maximum lifetime and memory, and how it is reset. Only link retransmissions of identical frame bytes may be combined. Record-level retransmissions are different frames and MUST NOT be combined unless the profile explicitly marks that as safe.

### 11.8 Registration checklist

A profile registration contains: ID and version, waveform reference and licence, robust mode, MTU, discovery maximum, modes and ladder, link ARQ, half-duplex timing, timing-quality declaration (3.6), metrics supported, soft combining, occupied bandwidth per mode relative to the dial frequency, and its own golden vectors and failure tests.

## 12. QSY extension (optional)

QSY moves an established session from the discovery channel to a working channel, usually on the same band (12.1), and keeps every record, channel and sequence space intact. It is enabled only when both stations negotiate capability bit 0 and both adapters meet the timing bound (3.6). It is not required for v1 conformance. A session moves when the operators of both stations want it, or when an operator lets his station go along by itself (12.1).

### 12.1 Frequencies and candidates

Frequencies are the transceiver's USB dial frequency in Hz. The link profile defines the occupied passband relative to the dial. A candidate that a station's own operator names is proposed as it was named. A station whose operator can be asked asks him about a candidate that another station proposes, and he may go to any. A QSY keeps the session's link profile; changing profile requires a new session.

**What a station accepts by itself.** An operator may let his station accept a proposal without being asked. That is off unless he turns it on. By itself a station accepts only a candidate on the band it is on, with the whole occupied passband of the link profile's widest mode inside it: the antenna serves the station there, and no tuning carrier may be keyed during a rendezvous (12.3). A candidate on another band is always the operator's decision. The responder takes the first candidate, in the initiator's order, that it may accept by itself; when there is none, it asks. A station that cannot ask rejects: with reason 1 or 3 when every candidate fails for that reason, reason 4 when it may not accept by itself, else reason 0.

**While the operator is asked,** the responder sends no data of the session and does not answer the proposal. A repeated QSY\_PROPOSE says that the initiator still waits. An answer that would meet the next QSY\_PROPOSE goes out after it. When no further QSY\_PROPOSE comes, or another frame of the initiator, the initiator has given up, and the session goes on where it is.

### 12.2 Frames (session envelope)

| Frame | Fields |
| --- | --- |
| QSY\_PROPOSE (0x40) | Transition ID (2), evaluation window (2, units of 100 ms), candidate count (1, 1-3), candidates: dial frequency (4) and channel profile (2) each |
| QSY\_ACCEPT (0x41) | Transition ID (2), selected candidate index (1) |
| QSY\_REJECT (0x42) | Transition ID (2), reason (1) |
| QSY\_COMMIT (0x43) | Transition ID (2), candidate index (1), remaining delay (2, 100 ms), confirmation window (2, 100 ms), retries remaining (1) |
| QSY\_COMMIT\_ACK (0x44) | Transition ID (2), candidate index (1) |

Transition IDs are chosen by the initiator, nonzero, incremented per new transaction with serial arithmetic; only the initiator may propose. A QSY frame with transition ID 0 is invalid. Reject reasons: 0 no suitable candidate, 1 frequency not permitted, 2 channel occupied, 3 local radio limitation, 4 operator declined, 5 conflicting duplicate, 6 another transaction active.

### 12.3 Procedure

1. **Propose.** The initiator quiesces new record data, waits a bounded time for outstanding ACKs, and sends QSY\_PROPOSE on the current channel.
2. **Accept or reject.** The responder answers by itself where it may, within the evaluation window, or asks its operator (12.1).
3. **Commit.** The initiator sends QSY\_COMMIT. The transition instant is the end of that frame plus the remaining delay. Retransmitted COMMITs carry the remaining delay to the same instant.
4. **Commit ACK.** The responder fixes its transition instant from the first valid COMMIT and answers QSY\_COMMIT\_ACK.
5. **Retune.** At its own transition instant each station retunes and settles. The responder only listens. Neither station keys a tuning carrier (13.3) during the rendezvous.
6. **Rendezvous.** The initiator sends LINK\_PROBE carrying the transition ID, repeated at the link profile's rendezvous interval within the confirmation window. The responder answers each with LINK\_PROBE\_REPLY. The initiator is CONNECTED on the first reply; the responder is CONNECTED on the next valid initiator frame after its reply.

**Timing anchors.** The initiator anchors on its TX-completion event for the COMMIT, the responder on its RX-completion event for the same frame, each on its own monotonic clock. The remaining delay MUST satisfy `delay >= retries x (COMMIT airtime + ACK airtime + 2 x turnaround) + retune and settle margin`. No UTC is needed.

**Transition policy.** A station that has sent or accepted a valid COMMIT moves on schedule even if COMMIT\_ACK is lost. One wasted move is preferred to one station stranded.

### 12.4 Duplicates and conflicts

- Same transition ID and same candidates: resend the cached ACCEPT or REJECT; the evaluation window is not restarted.
- Same transition ID, different candidates: QSY\_REJECT reason 5.
- Older transition ID: discard. New proposal while a transaction is active: reason 6.
- Duplicate COMMIT: resend COMMIT\_ACK. Its implied instant is checked against the fixed one within the relative timing bound and never moves it.

### 12.5 Failure and recovery

If the confirmation window ends without CONNECTED, both stations stop data, retune to the original discovery channel and enter LINK\_RECOVERY there, with RESUME cause 1 and the transition ID. The responder accepts a RESUME only if the transition ID matches the transaction it saw in QSY\_PROPOSE, so recovery works even if it never received COMMIT and never moved. After a failed QSY there is no automatic second attempt; the operator may start a new transaction.

### 12.6 QSY states

| Station | State | Event | Action | Next |
| --- | --- | --- | --- | --- |
| Initiator | QSY\_PROPOSED | QSY\_ACCEPT | Send QSY\_COMMIT | COMMIT\_SENT |
| Initiator | QSY\_PROPOSED | QSY\_REJECT or timeout after retries | Resume data on current channel | CONNECTED |
| Initiator | COMMIT\_SENT | COMMIT\_ACK, or retries exhausted | Keep schedule | QSY\_WAIT |
| Initiator | QSY\_WAIT | Transition instant | Retune; send LINK\_PROBE (transition ID) | QSY\_RENDEZVOUS |
| Initiator | QSY\_RENDEZVOUS | LINK\_PROBE\_REPLY with transition ID | Resume data | CONNECTED |
| Initiator | QSY\_RENDEZVOUS | Confirmation window ends | Return; send RESUME (cause 1) | LINK\_RECOVERY |
| Responder | CONNECTED | QSY\_PROPOSE | Evaluate; send ACCEPT or REJECT | QSY\_ACCEPTED or CONNECTED |
| Responder | QSY\_ACCEPTED | QSY\_COMMIT | Fix instant; send COMMIT\_ACK | QSY\_WAIT |
| Responder | QSY\_ACCEPTED | No COMMIT in time | Stay | CONNECTED |
| Responder | QSY\_WAIT | Transition instant | Retune; listen | QSY\_RENDEZVOUS |
| Responder | QSY\_RENDEZVOUS | LINK\_PROBE with transition ID | Send LINK\_PROBE\_REPLY | QSY\_RENDEZVOUS |
| Responder | QSY\_RENDEZVOUS | Other valid initiator frame after a reply | Resume | CONNECTED |
| Responder | QSY\_RENDEZVOUS | Confirmation window ends | Return; listen | LINK\_RECOVERY |

A QSY proposal reserves nothing and authorizes nothing. Operator authorization and channel assessment still apply on the new frequency.

### 12.7 The station's radio

A QSY retunes the station's radio, which its discovery and all its sessions share. A station with one radio:

- proposes QSY only for its only session, and as responder rejects with reason 3 while it has another session;
- opens and accepts no other session while one of its sessions is in a QSY transaction or the radio is off the discovery frequency, and ignores a session request heard then;
- sends no discovery-envelope frame off the discovery frequency except RESUME and RESUME\_ACK, which belong to a session and go out on the frequency it is on;
- sends nothing while a retune is pending or settling, and nothing at all if it cannot return to the discovery frequency, until the operator retunes the radio;
- returns to its discovery channel when a moved session closes (8.5), for any reason, including a recovery that ends without the session, and sends nothing until it has settled there. A moved session that loses its link recovers on the working frequency (8.3), so the station stays there until that recovery ends.

## 13. Security, gateway and regulation

Pyrsos v1 provides integrity against accidental errors, stale-frame rejection and bounded resource use, and nothing more on the air: no confidentiality, no authentication. The real security boundary is the gateway, which alone can key a transmitter.

### 13.1 Threat model

| Threat | v1 position |
| --- | --- |
| Accidental corruption | CRC-32C plus link FEC; discard on failure |
| Stale or delayed frames from an earlier session | Random Session ID halves and the anti-replay window (4.2, 4.4) |
| Duplicates from link retries or the air | Anti-replay window; idempotent handlers |
| Spoofed frames (fake DISCONNECT, RESUME, ACK) | Not prevented. Anyone who heard the Session ID can forge frames. Accepted and documented |
| Resource exhaustion by malformed or hostile frames | Validation before allocation (5.4), fixed budgets, bounded caches and retries |
| Unauthorized RF transmission through the gateway | Gateway authentication, authorization and the transmit controller (13.2, 13.3) |
| Third-party traffic contrary to licence conditions | Gateway policy and operator control |

Pyrsos defines no encryption. The transport carries an application's data as it is given and does not examine or restrict it. What an application sends, and whether the rules that apply to the station allow it, is the responsibility of its developer and of the operator. Authentication of the transport's own frames would be a separate extension.

### 13.2 Gateway API

The API is not part of the RF protocol: an implementation of Pyrsos need not offer this API, or any API like it, to conform. A gateway that does let applications submit traffic or control the station follows these rules, which are normative:

- Listen on localhost by default. Remote access requires explicit configuration and authenticated clients, and TLS for clients beyond the local network: without TLS, only addresses of the local network are served.
- Separate roles: **viewer** (read state), **user** (submit and read messages), **operator** (sessions, beacons, QSY, channel and radio settings). Only an operator-authorized policy can cause transmission.
- Rate-limit submissions per client and cap queued records per user.
- Every submission carries a client-generated idempotency key, persisted before anything is queued; a repeated key returns the existing state and never queues a second transmission.
- No endpoint exposes PTT or raw radio control. A WebSocket connection is never permission to transmit.

The reference implementation's resources and events, given for orientation and informative: `/api/v1/status`, `/radio`, `/stations`, `/sessions`, `/sessions/{id}/channels`, `/messages`, `/beacon`, with events `station.*`, `session.*`, `record.*`, `message.queued|sending|delivered|failed|pending_retry`, `message.received`, `radio.*`, `link.metrics`. `message.received` announces a new Pyrsos-IM message stored in the inbox, with its `uid` (16 hexadecimal digits), `from` (the sender's callsign), `text` and `created` (the sender's UTC Unix seconds, 0 if unknown). It is sent once per stored message, never for a duplicate or a rejected record, and only to clients that may read messages (user and operator).

**Antenna tuner.** An operator may ask the gateway to tune the station's antenna tuner for a given frequency. The gateway sets the radio to that frequency and starts the tuner through its own radio control, for example a radio's built-in tuner over CAT; the request names a frequency, never a PTT action. Results are reported as `radio.tune_started`, `radio.tune_completed` and `radio.tune_failed`. A station may also be configured to tune automatically before its first transmission on a frequency it has not tuned for.

### 13.3 Transmit controller

The operator is responsible for how the station is used. A frequency that the operator chooses, for traffic or for a tune, is the operator's authorization to transmit there, and the controller compares it with no band plan. Nothing is transmitted on a frequency that the operator neither chose nor allowed.

Every transmission passes through one transmit controller that enforces operator authorization, the occupied passband at the authorized frequency, minimum listen period and energy threshold (the adapter's busy detector applies the threshold; the controller keys only on a quiet assessment at least the listen period old, and with no detector declared, on the listen period alone), maximum transmit duration, duty-cycle limits, a hardware or software PTT timeout with PTT state verification, emergency stop, and safe behaviour on browser disconnects, adapter failures and gateway restarts: PTT is released by the most direct path the station has, nothing is transmitted until it reads back released, and queued transmissions are cancelled rather than replayed blindly after a restart. The controller cannot release PTT once its own process has died. A PTT line that drops with the process then releases it; PTT keyed by a command to the radio may stay keyed until the radio itself ends it or is switched off.

**Duty cycle.** The controller enforces two limits: the maximum continuous key-down (from the link profile) and the cumulative transmit time within a rolling window (default 10 minutes, with the permitted fraction configured per radio). Every transmission counts toward both, control frames and retransmissions included, because the transmitter heats the same whatever it sends. A transmission that would exceed either limit is delayed, not truncated.

**Tuning carriers.** A tuning carrier is a transmission. It passes through the controller like any burst: the operator's request, the listen period, its own maximum duration from the station configuration, and both duty-cycle limits. An operator may tune during a session: the tune waits for the burst under way, or for the end of a QSY transaction, the session's frames wait for the tune, and the session goes on. A tune ends at once when the tuner reports completion or failure.

**Radio health during transmission.** Radio and adapter health are monitored before and during every transmission. Any loss of radio control, or an adapter reporting `restarting` or `failed`, aborts the transmission and releases PTT; transmission stays inhibited until recovery is verified. An adapter reporting `degraded` keeps transmitting, with its reduced capabilities reported. The adapter's recovery (`ready` again) and the radio's recovery (PTT read back released, the radio answering) are checked separately: one never clears the other's fault.

### 13.4 Persistence

SQLite is the initial store. Persisted: station observations (each with the dial frequency, channel profile and link profile it was made on), sessions history, Pyrsos-IM messages with UIDs and states, the duplicate store, idempotency keys, profiles and settings. Transport session state is not persisted; after a restart the gateway reconciles radio state first and starts new sessions, and Pyrsos-IM retries unconfirmed messages under their original UIDs.

### 13.5 Regulatory review

A formal review is required before RF behaviour is frozen, covering Greek amateur regulations, the ITU Radio Regulations, IARU Region 1 band plans and guidance, beaconing, identification, permitted digital segments and bandwidths, automatic frequency changes, tuning carriers and automatic tuning, unattended and automatic operation, gateways and third-party traffic. The review informs the defaults and the documents of Pyrsos; it adds no restriction to what an operator chooses (13.3).

### 13.6 Security features of applications

An application that adds security features of its own, such as encryption or signatures, defines them in its own specification. They are not part of Pyrsos, and the transport neither needs nor checks them.

## 14. Conformance

An implementation conforms to Pyrsos v1 core when it reproduces every valid vector byte for byte, rejects every invalid vector as stated, and passes the core test catalogue in the deterministic simulator. The normative vector set is the file `vectors/pyrsos-v1-vectors.json`: 31 valid frames covering every frame type, 35 invalid frames (one or more per validation rule), 7 Pyrsos-IM record cases, anti-replay window sequences and callsign-ordering cases. It is produced by `vectors/generate_vectors.py`, which builds every byte by hand from this document and never imports the codec; all CRCs were cross-checked against an independent CRC-32C library.

### 14.1 Vector format and rules

Vectors are language-neutral JSON: field values, `payload_hex`, `frame_hex` (uppercase, no separators, CRC included) and, for invalid vectors, `expected`. A conforming decoder turns `frame_hex` into the stated fields; a conforming encoder turns the fields into exactly `frame_hex`. Expected bytes are always produced independently of the encoder under test.

The session vectors use Session ID `0x3A7C51E2` between initiator `SV1TEU` (half `0x3A7C`) and responder `QD1ABC` (half `0x51E2`). Link profile `0x8001` v1 is an experimental placeholder until real profiles are registered.

```json
[
  {"id": "V-BEACON-001", "envelope": "discovery", "source": "SV1TEU", "sequence": 1,
   "frame_hex": "010100000106005356315445550000020E1000010203800101030300010101044B4D313802E52A8C"},
  {"id": "V-SESSION-REQUEST-001", "envelope": "discovery", "source": "SV1TEU", "destination": "QD1ABC", "sequence": 2,
   "description": "Request 1, half 0x3A7C, offer 0x8001 v1, channel 1 = Pyrsos-IM v1 with max text 4096",
   "frame_hex": "0102000002060653563154455551443141424300013A7C0002000010000040018001010100010104100210009D4F4A90"},
  {"id": "V-SESSION-ACCEPT-001", "envelope": "discovery", "source": "QD1ABC", "destination": "SV1TEU", "sequence": 7,
   "description": "Session 0x3A7C51E2, link 0x8001 v1, channel 1 accepted, responder max text 1024",
   "frame_hex": "0103000007060651443141424353563154455500013A7C51E20002000010000040800101010004100204002ECF9E23"},
  {"id": "V-RECORD-SINGLE-IM-001", "envelope": "session", "flags": "02", "sequence": 0,
   "description": "Channel 1 record 0: Pyrsos-IM MESSAGE 'ΓΕΙΑ 73'",
   "frame_hex": "0130023A7C51E20000010000010123456789ABCDEF6AFC41C0CE93CE95CE99CE912037331F8AA9D0"},
  {"id": "V-RECORD-ACK-MULTI-001", "envelope": "session", "flags": "01", "sequence": 2,
   "description": "Credit 40; record 2 RECEIVED; record 3 REJECTED 0x84; record 4 PARTIAL fragments 8 and 10",
   "frame_hex": "0132013A7C51E200020028030100020101000303840100040000080105F04BFEB0"},
  {"id": "V-RESUME-001", "envelope": "discovery", "source": "SV1TEU", "destination": "QD1ABC", "sequence": 9,
   "frame_hex": "010500000906065356315445555144314142433A7C51E20000003C4728FE"}
]
```

The excerpt above is illustrative; where it and the file differ, the file wins. New frame types, TLVs or rules MUST add their vectors to the generator in the same change.

### 14.2 Simulator

A deterministic simulator runs the same state-machine code as the gateway, with an injected clock per station and a fixed random seed per run. It MUST model:

- **Multiple stations on a shared channel:** simultaneous beacons and requests, collisions, hidden terminals, near/far and capture.
- **Burst loss** (two-state Gilbert-Elliott) plus independent loss, **asymmetric paths**, and independent loss of link ACKs and record ACKs.
- **Half-duplex deafness**, variable delay, duplication and reordering.
- **Clock offset, drift and timestamp error** per adapter declaration, swept from 0 to 5 s relative.
- **Radio faults:** PTT latency, turnaround, retune latency and failure, radio and adapter disconnect, gateway restart.
- **Rate-change faults:** lost, delayed, duplicated proposals, confirmations, first bursts and rollbacks.

Before any RF trial each candidate link profile is also run through a Watterson-style HF channel simulator (multipath, Doppler, fading, impulsive noise, frequency offset).

### 14.3 Invariants (checked on every simulated run)

1. Every session reaches CONNECTED or CLOSED at both ends within a bounded time for any finite loss pattern, provided every frame that is delivered arrives within a bounded delay and timers fire as scheduled.
2. No frame waits on a missing sequence number; no sequence number is reused for different bytes.
3. A record is reported ACCEPTED only after the receiving application accepted it; an Pyrsos-IM message is never shown twice.
4. A link ACK never changes record state.
5. Every retry loop, cache, buffer and timer is bounded; no duplicate frame restarts a timer.
6. A station never acts on a frame with an unknown Session ID or wrong DIR.
7. No data is sent after CLOSED; after any fault the controller releases PTT by every path it still has, and nothing is transmitted until PTT reads back released.
8. A failed QSY returns both stations to the discovery channel.
9. Sender credit is never exceeded by new fragments.
10. A failed or ambiguous rate change ends in the last mode both sides confirmed, with the robust mode usable throughout.

### 14.4 Test catalogue

| ID | Area | Test | Required result |
| --- | --- | --- | --- |
| C01 | Codec | CRC-32C of `123456789` | `0xE3069283` |
| C02 | Codec | All golden vectors | Byte-exact encode and decode |
| C03 | Codec | Bad CRC, unknown version, unknown type | Discarded |
| C04 | Codec | Reserved flag set | Discarded |
| C05 | Codec | Truncated, trailing bytes, frame above MTU | Rejected before allocation |
| C06 | Codec | Invalid callsigns (length 0 or 13, `//`, leading `/`, lowercase) | Rejected |
| C07 | Codec | Unknown optional TLV / unknown critical TLV | Skipped / frame rejected |
| C08 | Codec | TLVs not filling payload exactly | Rejected |
| C09 | Codec | Invalid Maidenhead locator | Beacon rejected |
| A01 | Anti-replay | Sequence wrap 65535 to 0 | Accepted in order |
| A02 | Anti-replay | Gap: frame 10 lost forever, 11 to 13 arrive | 11 to 13 processed immediately |
| A03 | Anti-replay | Duplicate inside window | Payload not reprocessed; duplicate response only |
| A04 | Anti-replay | Frame older than window | Discarded |
| A05 | Anti-replay | Delayed frame from a previous session of the same pair | Discarded (unknown Session ID) |
| A06 | Anti-replay | Station restarts within the peer's presence TTL, with a new random discovery sequence | Silent for the discovery idle limit; its next frames are accepted |
| S01 | Session | Normal setup | Both CONNECTED after 2 frames + implicit confirm |
| S02 | Session | Lost ACCEPT | Retry gets cached ACCEPT; one session |
| S03 | Session | Lost first initiator frame | Responder stays ACCEPTED; next frame connects it |
| S04 | Session | No common link profile | REJECT reason 2 |
| S05 | Session | ACCEPT selecting an unoffered profile | Initiator fails locally, sends nothing |
| S06 | Session | Glare, both heard | One session; lower callsign's request wins |
| S07 | Session | Glare, collision | One session, or, if every attempt of both collides, both setups reported failed after the retry limit |
| S08 | Session | Busy station | Explicit REJECT reason 1, never silence |
| S09 | Session | Session ID halves | Never zero; unique among open sessions; not reused within horizon |
| S10 | Session | Channel accepted for some, rejected for others | Session up; only accepted channels usable |
| H01 | Channels | Both stations open channels at once | No collision (split ranges) |
| H02 | Channels | Close with records in flight | Undecided records end REJECTED 0x03 at the receiver; accepted ones stay ACCEPTED; the sender reports REJECTED 0x03 if nothing went on the air, else delivery unknown |
| R01 | Records | Single-frame record | RECORD\_SINGLE; ACCEPTED |
| R02 | Records | 300-fragment record, out-of-order arrival | Correct reassembly |
| R03 | Records | Partial ACKs across several frames | Sender accumulates; never clears a bit |
| R04 | Records | Only missing fragments resent | New sequence numbers, identical fragment bytes |
| R05 | Records | Conflicting fragment bytes or count | REJECTED 0x02 |
| R06 | Records | Count above max record size; running total above max | Rejected before or at overflow |
| R07 | Records | RECEIVED then slow application | No retransmission; ACCEPTED later |
| R08 | Records | Application timeout | REJECTED 0x84 |
| R09 | Records | Lost final ACK, retransmission or poll | Same final status, no redelivery |
| R10 | Records | Cancel before and after acceptance | REJECTED 0x05 / ACCEPTED |
| R11 | Records | Bitmap bits beyond count | Entry ignored |
| R12 | Records | Retry exhaustion | Reported "delivery unknown" |
| F01 | Flow | Credit 0 | Sender stops new data, probes, resumes on credit |
| F02 | Flow | Sender exceeds credit | Excess not acknowledged |
| D01 | Datagram | Datagram without capability | Not sent / discarded |
| L01 | Liveness | Idle keepalive and silence | Bounded probe and loss detection |
| L02 | Recovery | Short fade | RESUME; session preserved; only missing data resent |
| L03 | Recovery | Responder restarted | RESUME\_ACK status 1; new session; IM deduplicated |
| L04 | Recovery | Budget exhausted | Both CLOSED within budget + passive deadline |
| L05 | Recovery | One-sided loss either way | Returns to CONNECTED without new session |
| L06 | Disconnect | Duplicate DISCONNECT; callsign mismatch | ACK resent; mismatch ignored |
| L07 | Errors | ERROR in reply to ERROR | No ERROR sent |
| M01 | Pyrsos-IM | Greek multi-fragment message | Exact text delivered |
| M02 | Pyrsos-IM | Invalid UTF-8 | REJECTED 0x10 |
| M03 | Pyrsos-IM | Same UID in a new session | Accepted, shown once |
| M04 | Pyrsos-IM | Inbox commit failure | REJECTED 0x93; never ACCEPTED |
| M05 | Pyrsos-IM | Crash after commit before ACK | Retry accepted as duplicate, shown once |
| K01 | Link | Link retransmission | Same bytes and sequence; no second processing |
| K02 | Link | Adapter accepts job, TX fails | No TX-completion; record retried |
| K03 | Link | Modem with and without native ARQ | Bounded link ARQ either way |
| K04 | Link | Receiver-driven upshift, lost first burst | Rollback to confirmed mode; robust mode usable |
| K05 | Link | Adapter swap | All transport and IM tests pass with two adapters |
| G01 | Gateway | Browser reconnect with same idempotency key | No second transmission |
| G02 | Gateway | Restart mid-transmission | PTT released; no blind replay |
| G03 | Gateway | Unauthenticated remote client | No access |
| Q01 | QSY | Lost COMMIT / lost COMMIT\_ACK | Both follow schedule or both recover |
| Q02 | QSY | Duplicate or delayed COMMIT | Instant unchanged |
| Q03 | QSY | Responder never got COMMIT | RESUME with matching transition ID reconnects |
| Q04 | QSY | Timing error sweep 0 to 5 s | Failure region reported |
| Q05 | QSY | Adapter fails timing bound | QSY disabled; sessions unaffected |

Q tests apply only to implementations claiming the QSY extension.

## 15. Reference implementation, roadmap and governance

The Python reference implementation is built so that wire bugs, protocol bugs and radio bugs live in different packages, and the simulator executes exactly the code the gateway runs. Independent implementations are a goal, not a later test.

### 15.1 Implementation rules

- **Pure state machines.** `(state, event, context) -> (actions, next state)`. No I/O, no clock reads, no database, no radio.
- **Injected time.** Monotonic and UTC clocks come from an interface; the simulator gives each station its own.
- **Protocol never keys PTT.** It emits a transmit request; only the transmit controller acts.
- **Validation before allocation** exactly in the order of 5.4.
- **Layered identifiers.** Sequence numbers, record IDs, transition IDs and IM UIDs are separate types in code and never converted into each other.
- **Vectors first.** Codecs are written against the JSON vectors before any state machine exists.

| Package | Responsibility |
| --- | --- |
| `pyrsos/codec/` | CRC-32C, envelopes, frame and TLV codecs, callsign representation |
| `pyrsos/transport/` | Anti-replay, sessions, channels, records, datagrams, flow control, scheduler, recovery, QSY |
| `pyrsos/state/` | Pure initiator, responder and QSY machines and timers |
| `pyrsos/link_api/` | Adapter contract, job lifecycle, profile registry, metrics model |
| `pyrsos/adapters/<name>/` | One adapter per modem: fake, loopback, then real modems |
| `pyrsos/apps/im/` | Pyrsos-IM codec, durable inbox, duplicate store, delivery states |
| `pyrsos/gateway/` | API, auth, persistence, radio control, transmit controller |
| `pyrsos/sim/` | Multi-station channel, fault models, deterministic runner |
| `vectors/` and `tests/` | Shared JSON vectors and the conformance catalogue |

### 15.2 Milestones and gates

1. **M0 Spec freeze for core.** Gate: this document reviewed; vectors extended per 14.1 and reproduced by a second, independent codec (for example Rust or C).
2. **M1 Codecs.** Gate: tests C01 to C09 and A01 to A04 pass; fuzzing finds no crash or unbounded allocation.
3. **M2 Adapter contract.** Fake and loopback adapters with fault injection. Gate: K01 to K03 pass on the fake adapter.
4. **M3 Sessions, channels, liveness, recovery.** Gate: S, H, L tests, A05 and A06, and invariants 1, 2, 5 to 7 in the simulator.
5. **M4 Records, datagrams, flow control.** Gate: R, F, D tests; invariants 3, 4, 9.
6. **M5 Pyrsos-IM and gateway.** Gate: M and G tests.
7. **M6 Multi-station simulation and QSY.** QSY (section 12) is built and tested on Pyrsos-SIM. Gate: shared-channel scenarios with 10 or more stations stay within beacon occupancy targets and resolve glare; Q01 to Q05 pass; the scenarios run with and without QSY and the report states the difference.
8. **M7 First real link profile.** Evaluate open modems such as ARDOP, FreeDATA/Codec2 modes and Mercury, in no set order, on narrowband performance, MTU, burst behaviour, link ARQ, robust mode, timing uncertainty, Linux support and licence. Gate: one registered profile passes K04 and K05 in a Watterson simulation.
9. **M8 RF trials.** Gate: regulatory review done, including automatic frequency changes (13.5); timers recalibrated from measured airtime and turnaround. QSY stays off on air until the review clears it and a link profile meets the timing bound (3.6).
10. **M9 Extensions.** QSY enabled on air where M8 cleared it, tuned adaptive rate, new application profiles (file transfer, telemetry), store-and-forward as an application service.
11. **M10 Independent interoperability.** Gate: a second implementation with a different adapter passes the full catalogue against the reference.
12. **M11 Optional Pyrsos-native modem.** Just another link profile, with no special status.

### 15.3 Governance and openness

Pyrsos protects the amateur-radio ethic of shared knowledge with copyleft and open-registry rules, not with a non-commercial clause. A non-commercial clause would make Pyrsos non-free software, keep it out of Linux distributions, conflict with GPL code from other amateur projects, and impose the same kind of control Pyrsos exists to escape. Strong copyleft achieves the actual goal: nobody can turn Pyrsos code into a closed product or a closed hosted service.

| Asset | Licence or rule | Effect |
| --- | --- | --- |
| Reference implementation (transport, adapters, gateway, simulator, tools) | GNU AGPL-3.0-or-later | Anyone may use, study, modify and share. Whoever distributes it, or runs a modified version as a network service, must offer the complete source under the same licence to the people who receive it or use it |
| Specification, registries, golden vectors and generator | CC BY-SA 4.0 | Derived specifications stay open under the same terms |
| The protocol itself | Open Protocol Pledge (`PROTOCOL-PLEDGE.md`) | Anyone may implement Pyrsos without fee or permission |
| Contributions | Developer Certificate of Origin (signed-off commits), no CLA | Contributors keep the copyright in their contributions, so the project cannot relicense them on its own |
| Interoperable and registered IDs (link and application profiles `0x0001`-`0x7FFF`, see 5.8) | Granted only to profiles with a fully published over-the-air definition and at least one implementation under an OSI-approved licence | A closed waveform can never become an interoperable Pyrsos profile; it stays in the experimental range |
| The names "Pyrsos" and "Pyrsos compatible" | Project policy: used only for implementations that pass the conformance suite and publish their source under an OSI-approved licence | The project endorses and lists only open implementations |

- **Public artifacts.** Specification, registries, vectors and conformance suite live in one public repository with the reference implementation.
- **Change process.** Numbered enhancement proposals (`docs/proposals/`) with rationale, wire impact and new vectors. Envelope or core-frame changes need a wire-version review; changes inside one application or link profile do not.
- **Experimental numbers are not registered.** A developer picks one from `0x8000` to `0xFFFF` at random, and nobody reviews it or keeps a list. Two applications may have the same number, so an application that uses one SHOULD identify itself in a parameter of its channels (5.7) and refuse a channel whose identity is another.
- **A registered number that is withdrawn** stays in the registry, marked, and is not given to another profile.
- **Decisions.** The project maintainer, currently SV1TEU, has final authority over enhancement proposals, assignments of interoperable and registered IDs, and the use of the Pyrsos names. Contributions, participation and technical review do not confer ownership of the project or authority over its decisions.
- **Independence.** No proprietary modem protocol is ever reverse-engineered or required, and no implementation, maintainer or vendor is privileged by the specification.

## 16. Open decisions and changes from v0.5.2

Nothing is open for development: every item below is a decided default that measurement or a real application may revise later through an enhancement proposal. Section 16.2 records how each v0.5.2 issue and external-review finding was resolved.

### 16.1 Decided defaults and deferred work

| Item | Decision now | Revisited when |
| --- | --- | --- |
| Link profile for development | `0x8001` Pyrsos-SIM v1 (Appendix A) | Simulation only; real profiles registered after the M7 modem evaluation |
| MTU, link timers, rate ladder | Appendix A values | Per real profile, from measurement |
| Anti-replay window | 64 | Per real profile |
| Beacon airtime and interval | Formula in 6.2; simulated T\_b = 2.0 s | After measuring real beacon airtime |
| Session, recovery and record timers | Section 9.4 | After RF trials (M8) |
| Pyrsos-IM duplicate retention / message expiry | 30 days / 24 h | After field use |
| Authentication | None in v1, not planned | Only via an enhancement proposal |
| Licensing and governance | Section 15.3 | Fixed |
| Regulatory review | A task before RF trials (M8); every RF behaviour is configurable, so code structure does not depend on its outcome | Before M8 |
| Antenna tuning during QSY | A tuning carrier is never keyed in a rendezvous (12.3); a station goes along by itself only on the band it is on, and to another band only when its operator says so (12.1). A tuner that restores a remembered setting without a carrier is not counted | After measuring tuner memory on hardware |
| Hardware beyond radio and tuner (external tuners, rotators, antenna switches) | Gateway hardware adapters, separate from modem adapters; outside this specification | When a station needs them |
| Reliable streams, ordered delivery, read receipts, file transfer, store-and-forward | Deferred; records, channels and TLVs already leave room | When an application needs them |

### 16.2 Resolution of review findings

| Finding | Source | Decision in v1.0 | Why |
| --- | --- | --- | --- |
| In-order delivery deadlocks when a frame is lost and the record is resent under a new sequence | Review P0 | Adopted: sequence numbers are anti-replay only (4.4) | Removes the deadlock and head-of-line blocking between unrelated traffic |
| LINK\_RECOVERY had no procedure | Review P0 | Adopted: RESUME/RESUME\_ACK, initiator-driven, bounded budget (8.3) | One mechanism for link loss and failed QSY; restarted peers answer "unknown session" |
| Session handle reuse lets stale frames hit a new session | Review P0 | Adopted differently: 32-bit ID from two random, locally unique halves | Same protection as a 64-bit nonce for 4 bytes per frame instead of 8+, and no collision check |
| Profile version not negotiated; responder cannot know initiator's profiles | Review P0 | Adopted: ID + version, ordered offer list, deterministic selection (6.4) | Exact interop identity; no guessing |
| Reliability owned by Pyrsos-IM | Review P0 | Adopted: reliable records and datagrams in the transport (7) | Future applications reuse it; IM shrinks to message semantics |
| Transport receipt vs application acceptance | Review | Adopted: RECEIVED vs ACCEPTED statuses (7.5) | Keeps the v0.5.2 durable-inbox guarantee without withholding a bitmap bit |
| Logical channels | Review (future) | Adopted now, 1 byte per data frame | Adding them later would change every data frame |
| Flow control, priorities, airtime fairness, cancellation, expiry | Review | Adopted: credit on the wire (7.7), scheduler as local SHOULD (7.9) | Only credit must interoperate; scheduling is local policy |
| Adapter lifecycle, backpressure, cancel, health, frame boundaries | Review | Adopted (3.5) | Prevents confusing "queued" with "on air" with "delivered" |
| Multi-station simulator | Review | Adopted (14.2) | Shared-channel behaviour cannot be tested with two stations |
| 32-bit message IDs | Review | Modified: record IDs stay 16-bit per session; IM gets a 64-bit UID end to end | Fresh Session IDs make 16-bit record IDs safe; dedupe across sessions needs the UID |
| Critical vs optional unknown frames | Review | Replaced by "negotiate before use" (5.5) | A receiver never sees a frame type it did not agree to |
| Durable fragment custody before ACK | Review | Rejected: custody is session-scoped; only ACCEPTED is durable | Sessions do not survive restarts, so durable fragments buy nothing but disk writes |
| Postpone QSY and adaptive rate | Review | Adopted: QSY optional (12), rate inside link profiles | Neither should delay a working transport |
| Governance and licensing | Review | Adopted as proposal (15.3) | Openness needs process, not only source |
| Gateway authorization | Review | Adopted (13.2) | The gateway is the only real security boundary |
| QSY frames listed as discovery envelope yet relying on session handles | Own review | Fixed: QSY uses the session envelope | v0.5.2 was internally inconsistent |
| LINK\_READY three-way handshake even without QSY | Own review | Removed: implicit confirmation (6.6) | Saves at least one turnaround per session |
| Payload length fields duplicate link framing | Own review | Removed; link profile delimits frames | 2 bytes per frame, and one class of length bugs gone |
| Fragment size tied to current rate | Own review | Fixed MTU per session; faster modes pack more frames per burst (11.1) | Immutable fragments never need re-cutting after a downshift |
| Rate-proposal tie-break by callsign | Own review | Replaced by receiver-driven rate per direction (11.5) | One decider per direction; asymmetric paths handled naturally |
| KEEPALIVE, PING and RECOVERY\_HELLO as separate frames | Own review | Unified into LINK\_PROBE and RESUME | Fewer frame types, one tested path |
| No half-duplex turn hint | Own review | POLL flag (5.3) | Generic "your turn, answer now" without knowing the modem |
| Pair tag, collision reason 9, DISCONNECT return channel and grace fields | Own review | Removed | Made redundant by the new Session ID and the fixed return-to-discovery rule |
| "Placeholder" CRCs in v0.5.2 vectors | Both | Replaced: new vectors computed for v1 and independently verified (14.1) | Wire format changed; old vectors no longer apply |

### 16.3 Changes at a glance

| Item | v0.5.2 | v1.0 |
| --- | --- | --- |
| Wire version | `0x02` | `0x01` (fresh start) |
| Session envelope overhead | 17 bytes | 13 bytes |
| Session identity | Pair tag (4) + handle (2) | Session ID (4), two random halves |
| Sequence semantics | Ordered delivery | Anti-replay only |
| Reliability | Inside Pyrsos-IM | Transport records + datagrams |
| Applications per session | One | Many, via channels |
| Delivery confirmation | Withheld final bitmap bit or subtype-2 ACK | RECEIVED vs ACCEPTED status |
| Flow control | None | Receiver credit |
| Same-channel recovery | Unspecified | RESUME / RESUME\_ACK |
| QSY | Core | Optional extension |
| Rate tie-break | Lower callsign | Receiver decides per direction |

### 16.4 Revision history

| Revision | Date | Changes |
| --- | --- | --- |
| 1.0 rev 16 | 2027-01-01 | 5.3, 5.6 and 7.2: two stations that both set the new capability bit 3 may send a record packed, as raw DEFLATE; with any other station no byte on the air changes (decision 0178). 14: two valid vectors more and one invalid |
| 1.0 rev 15 | 2026-12-31 | 12, 12.1, 12.3, 16.1: the operator is asked about a QSY that another station proposes, and may go anywhere; by itself a station goes along only on the band it is on, when he lets it (decision 0170). 15.3: experimental numbers are not registered, and a withdrawn number is not given again (decision 0168). Wire format unchanged |
| 1.0 rev 14 | 2026-12-31 | 4.4: a station that keeps its discovery sequence over a restart needs no start-up silence (decision 0161). Wire format unchanged |
| 1.0 rev 13 | 2026-12-28 | 7.6, 7.7 and A.4: on a shared channel the record sender stretches its delivery ACK waits and limits new parts in flight by a congestion window, from its own loss estimate; nothing changes on a channel the station shares with no one (decision 0107). 12.1: which candidates a station can reach without a tuning carrier (decision 0100); 12.7: how sessions share the station's radio during and after a QSY (decision 0101); 16.1 row on antenna tuning during QSY. 6.2, 12.1 and 13.3: the operator chooses the frequency of the station, for traffic and for a tune, and no band plan is compared with that choice; a tune may be asked for during a session. 5.8: a channel profile restricts nobody. 13.1 and 13.6: the transport defines no encryption and does not restrict an application's data (decision 0127). 13.2: a gateway may serve its local network without TLS (decision 0146). 13.3 and the invariant on PTT: what the controller does after a fault, and what it cannot do once its process has died. No byte on the air changed |
| 1.0 rev 12 | 2026-12-05 | 3.5 defines `degraded`: valid bursts still, named reduced capabilities, `failed` otherwise; 13.3 says what each adapter health state does to transmission and keeps adapter and radio recovery apart (decision 0071). 13.2 states what is normative: the safety and security rules for a gateway that offers an API; the reference implementation's resource and event names are informative, and an implementation need not offer this API. 6.3: a Request ID stays reserved toward its peer while its session lives and 240 s after it closes (decision 0075). 7.1 says what a channel close does to undecided and accepted records at each end, and 7.3 why an expired incomplete record is 0x84; 8.3 stops the record delivery timers during recovery (decision 0072). 8.3: CALLSIGN_ID never ends recovery, and DISCONNECT during recovery closes (decision 0073). 7.1: a closed channel sends nothing more and its number starts afresh; refusals are cached for duplicates; an OPEN in the quarantine is refused (decision 0074). 7.9: a retransmission stays in its channel's class, ahead of new data there (decision 0077). 11.6: what very poor lets through, and lost starting recovery (decision 0077). 3.5: how long a channel assessment holds; 13.3: the energy threshold is the busy detector's, and the controller keys only on a quiet assessment (decision 0078). No byte on the air changed |
| 1.0 rev 11 | 2026-11-28 | Pyrsos-IM: a message whose record ended REJECTED 0x03 (channel closed) is Pending retry, not Failed (10.4, decision 0064). 13.2 lists the gateway event `message.received` with its payload (decision 0056). Editorial: enhancement proposals named in full (15.3, 16); the AGPL row states the source obligation exactly (15.3); M7 candidates (15.2); non-goals (1). No byte on the air changed |
| 1.0 rev 10 | 2026-11-27 | Public interoperability freeze (decision 0047, section 1); clarifications from building and testing the reference implementation, no byte on the air changed (decision 0048): adapter channel assessment (3.5); Session ID halves kept across restarts (4.2); channel access cannot prevent collisions (6.2); refused channels carry no parameters (6.4, 7.1); ERROR 0x0003 only for otherwise valid record frames, datagrams on channel 0 or 255 discarded, channel numbers quarantined (7.1); record-ID window for records arriving out of order (7.2); incomplete-record slots and admission (7.3); when a change counts as reported, and what a LINK\_PROBE is answered with (7.4); retry limits per fragment, local failures counted apart, the ACK wait, cancel (7.6); credit as a snapshot, its computation and its scope (7.7); datagram loss (7.8); local cancel of an unanswered request (9.1); the delay assumption of invariant 1 (14.3); S07 outcome (14.4); a lost RATE\_CONFIRM (A.5) |
| 1.0 rev 9 | 2026-11-24 | Antenna tuner support in the gateway (decision 0015), wire format unchanged: an operator tune request and its events (13.2); tuning carriers under the transmit controller, never during a session exchange or rendezvous (12.3, 13.3); tuning in the regulatory review (13.5); station observations keep their frequency and profiles (13.4); tuning during QSY and further station hardware added to 16.1 |
| 1.0 rev 8 | 2026-11-20 | QSY earlier and rule clarifications (decision 0011). 15.2: QSY is built and tested in simulation at M6 (Q01 to Q05 move from M9), used on air only after the M8 review; 12 says so. Clarified, wire format unchanged: field ranges in 5.4 step 8 and unassigned values; the initiator also verifies a nonzero responder half (6.4); reserved capability bits ignored (5.6); where a TLV type is known, repeated TLVs, invalid known values and critical application parameters (5.7); unassigned reasons and statuses (6.5, 7.1, 7.4, 8.3); RESUME transition ID by cause (8.3); the two cases that require ERROR (7.1, 8.6); QSY transition ID 0 invalid (12.2). New rules with invalid vectors: a BEACON lists at least one link profile (X-BEACON-EMPTYLINK-001) and RECORD\_SINGLE carries at least one byte (X-RECORD-EMPTY-001) |
| 1.0 rev 7 | 2026-11-18 | Governance, no wire change (decision 0008). 15.3: the contributor patent promise is withdrawn; the project maintainer has final authority over HEPs, interoperable and registered IDs and the Pyrsos names, and contributions confer no authority; the contributions row no longer claims relicensing is impossible |
| 1.0 rev 6 | 2026-11-18 | Review fixes (decision 0005). 4.4: discovery anti-replay state expires after a 120 s idle limit, and a station is silent on discovery for that long after start-up, so a restart within the peer's presence TTL is never judged stale; new test A06. 6.2: busy-channel deferral is bounded. 7.3: reassembly budget default. 13.3: duty-cycle window and radio health during transmission. Wire format unchanged |
| 1.0 rev 5 | 2026-11-18 | Project renamed from HFNET to Pyrsos (decision 0004); profile names Pyrsos-IM and Pyrsos-SIM, vector file `vectors/pyrsos-v1-vectors.json`. No wire change |
| 1.0 rev 4 | 2026-11-18 | Editorial, no wire change: 5.5 points DATAGRAM to section 7.8 (decision 0003) |
| 1.0 rev 3 | 2026-11-17 | Editorial, no wire change; first repository edition. 15.2: A05 moves from the M1 to the M3 gate (decision 0001). 15.3: the open-implementation rule names both ID classes of 5.8, interoperable and registered (decision 0002) |
| 1.0 rev 2 | 2026-11-17 | Ready for implementation: per-channel parameter blocks in session setup and channel replies; receiver record-ID window; RECORD\_SINGLE rule; datagram size; link ARQ "none"; CHANNEL\_CLOSE reasons; Appendix A Pyrsos-SIM profile; full vector file; licence and governance decided; open decisions converted to decided defaults |
| 1.0 rev 1 | 2026-11-17 | Redesign from v0.5.2 and external review (16.2, 16.3) |

## Appendix A. Link profile 0x8001 v1: Pyrsos-SIM

Pyrsos-SIM is the experimental link profile that the fake adapter, the loopback adapter and the simulator implement. Every transport and Pyrsos-IM test before M7 runs on it. It has no waveform and exists only in simulation.

### A.1 Parameters

| Parameter | Value |
| --- | --- |
| Profile ID, version | `0x8001`, 1 (experimental range) |
| Waveform | None; bursts are byte strings passed through the simulator's channel model |
| MTU | 256 bytes |
| Maximum discovery frame | 128 bytes |
| Frames per burst | 1 to 8 |
| Maximum burst duration | 10 s |
| Anti-replay window | 64 |
| Link ARQ | None (record ARQ only) |
| Soft combining | Not supported |
| Notional occupied bandwidth | 2500 Hz above the dial frequency, 300 to 2800 Hz audio |
| Timing events | TX completion = last byte of burst "on air"; RX completion = burst decoded; declared uncertainty 10 ms each, plus whatever error the simulator scenario injects |

### A.2 Modes and airtime

| Mode | Name | Net rate | Use |
| --: | --- | --- | --- |
| 0 | ROBUST | 300 bit/s | Robust mode: all control, discovery, recovery; session start |
| 1 | NORMAL | 1200 bit/s | Data |
| 2 | FAST | 2400 bit/s | Data |

Burst airtime is `0.5 s preamble + 8 x burst_bytes / rate`, where `burst_bytes` is the full burst format in A.3. The simulator uses this model for scheduling, occupancy and timers.

### A.3 Burst format (below Pyrsos)

| Field | Size |
| --- | --: |
| Burst type (0x00 data, 0x01 RATE\_REQUEST, 0x02 RATE\_ACCEPT, 0x03 RATE\_CONFIRM) | 1 |
| Mode | 1 |
| Data burst: frame count (1-8), then per frame length (2) and the Pyrsos frame | rest |
| Rate burst: transaction ID (1), requested mode (1) | 2 |

The simulator decides per burst, from its channel model, whether the whole burst is lost or delivered; delivered bursts are split back into exact Pyrsos frames. Rate bursts always use mode 0.

### A.4 Half-duplex timing

| Item | Value |
| --- | --- |
| PTT on latency | 50 ms |
| PTT off latency | 20 ms |
| Turnaround guard (T/R switch, AGC recovery) | 300 ms |
| Response after POLL | Within 1 s of RX completion, after the guard |
| Initial record ACK timeout | 6 s, then adapted from measured round trips (smoothed RTT + 4 x variance, bounded 3 to 60 s, doubled on each timeout); on a shared channel stretched by up to 3 x the loss estimate (7.6) |

### A.5 Receiver-driven rate control

- Each direction starts in mode 0. The receiver of a direction decides its rate.
- **Upshift** by one mode after 8 consecutive data bursts decoded in the current mode with SNR at least the target of the next mode (simulation targets: mode 1 needs 3 dB, mode 2 needs 9 dB), and at least 3 bursts since the last change.
- **Downshift** by one mode after 2 consecutive lost or undecodable data bursts, or SNR 3 dB below the current mode's target; to mode 0 at once after link loss or recovery.
- Exchange: the receiver sends RATE\_REQUEST (transaction, mode); the sender answers RATE\_ACCEPT (transaction, mode) and sends its next data burst in the new mode; the receiver sends RATE\_CONFIRM after decoding that burst.
- Until RATE\_CONFIRM, the receiver decodes both the old and new mode and the sender treats the old mode as the fallback. If the sender gets no RATE\_CONFIRM after 2 data bursts in the new mode, or RATE\_REQUEST/ACCEPT fails after 3 tries, both return to the last confirmed mode.
- The receiver repeats RATE\_CONFIRM with each of the next 2 data bursts it decodes in the new mode, and a sender takes a RATE\_CONFIRM for the change it accepted last even after falling back. The mode a sender uses is thus always one its receiver confirmed, or a pending one for at most 2 bursts.
- Transaction IDs increment per request; duplicates repeat the cached answer and never move a deadline.

### A.6 Metrics

The simulator supplies SNR per burst from its channel model, decode success and failure counts, current mode, and goodput. Quality classes for the scheduler (11.6): Good at or above 9 dB, Fair 3 to 9 dB, Poor 0 to 3 dB, Very poor below 0 dB, Lost after link loss.
