#!/usr/bin/env python3
# SPDX-License-Identifier: CC-BY-SA-4.0
"""Pyrsos v1 golden-vector generator.

Deliberately independent of the pyrsos codec package: every frame is built
by hand from the specification tables. Do not import pyrsos here.
Licence: CC BY-SA 4.0 (same as the specification).
"""

import datetime
import json
import pathlib


def crc32c(data: bytes) -> int:
    crc = 0xFFFFFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x82F63B78 if crc & 1 else crc >> 1
    return crc ^ 0xFFFFFFFF


assert crc32c(b"123456789") == 0xE3069283

VERSION = 0x01
SID = 0x3A7C51E2
I, R = "SV1TEU", "QD1ABC"


def be(n, l):
    return n.to_bytes(l, "big")


def cs(c):
    return bytes([len(c)]) + c.encode()


def tlv(t, v):
    return bytes([t, len(v)]) + v


def disc(t, seq, src, dst, payload, flags=0, version=VERSION):
    s, d = src.encode(), (dst or "").encode()
    h = bytes([version, t, flags]) + be(seq, 2) + bytes([len(s), len(d)]) + s + d + payload
    return h + be(crc32c(h), 4)


def sess(t, flags, seq, payload, sid=SID, version=VERSION):
    h = bytes([version, t, flags]) + be(sid, 4) + be(seq, 2) + payload
    return h + be(crc32c(h), 4)


valid, invalid = [], []


def V(id, desc, env, frame, payload, fields, **meta):
    valid.append(
        dict(
            id=id,
            description=desc,
            envelope=env,
            **meta,
            fields=fields,
            payload_hex=payload.hex().upper(),
            frame_hex=frame.hex().upper(),
        )
    )
    return frame


def X(id, desc, frame, expected, rule):
    invalid.append(
        dict(
            id=id,
            description=desc,
            frame_hex=frame.hex().upper(),
            expected=expected,
            spec_rule=rule,
        )
    )


D_I = dict(source=I, destination=R)
D_R = dict(source=R, destination=I)
S_I = dict(session_id=f"{SID:08X}", direction="initiator_to_responder")
S_R = dict(session_id=f"{SID:08X}", direction="responder_to_initiator")

# ---------- discovery envelope ----------
tl_link = tlv(0x02, be(0x8001, 2) + b"\x01")
tl_app = tlv(0x03, be(0x0001, 2) + b"\x01")
tl_loc = tlv(0x01, b"KM18")
p = b"\x00" + be(0x0002, 2) + be(3600, 2) + be(0x0001, 2) + tl_link + tl_app + tl_loc
beacon = V(
    "V-BEACON-001",
    "Available, datagrams, TTL 3600 s, channel profile 1, link 0x8001 v1, Pyrsos-IM v1, locator KM18",
    "discovery",
    disc(0x01, 1, I, None, p),
    p,
    dict(
        type="BEACON",
        sequence=1,
        status=0,
        capabilities=2,
        presence_ttl=3600,
        channel_profile=1,
        tlvs=[
            dict(type=2, link_profiles=[["0x8001", 1]]),
            dict(type=3, app_profiles=[["0x0001", 1]]),
            dict(type=1, locator="KM18"),
        ],
    ),
    source=I,
    destination=None,
)

im_params = tlv(0x10, be(4096, 2))
p = (
    be(1, 2)
    + be(0x3A7C, 2)
    + be(0x0002, 2)
    + be(4096, 4)
    + be(64, 2)
    + b"\x01"
    + be(0x8001, 2)
    + b"\x01"
    + b"\x01"
    + be(0x0001, 2)
    + b"\x01"
    + bytes([len(im_params)])
    + im_params
)
req = V(
    "V-SESSION-REQUEST-001",
    "Request 1, half 0x3A7C, caps 0x0002, max record 4096, credit 64, offer 0x8001 v1, channel 1 = Pyrsos-IM v1 with max text 4096",
    "discovery",
    disc(0x02, 2, I, R, p),
    p,
    dict(
        type="SESSION_REQUEST",
        sequence=2,
        request_id=1,
        initiator_half="0x3A7C",
        capabilities=2,
        max_record=4096,
        credit=64,
        link_offers=[["0x8001", 1]],
        channels=[dict(app="0x0001", version=1, params=[dict(type=0x10, max_text=4096)])],
        tlvs=[],
    ),
    **D_I,
)

im_params_r = tlv(0x10, be(1024, 2))
p = (
    be(1, 2)
    + be(SID, 4)
    + be(0x0002, 2)
    + be(4096, 4)
    + be(64, 2)
    + be(0x8001, 2)
    + b"\x01"
    + b"\x01"
    + b"\x00"
    + bytes([len(im_params_r)])
    + im_params_r
)
acc = V(
    "V-SESSION-ACCEPT-001",
    "Session 0x3A7C51E2, caps 0x0002, max record 4096, credit 64, link 0x8001 v1, channel 1 accepted with responder max text 1024",
    "discovery",
    disc(0x03, 7, R, I, p),
    p,
    dict(
        type="SESSION_ACCEPT",
        sequence=7,
        request_id=1,
        session_id=f"0x{SID:08X}",
        capabilities=2,
        max_record=4096,
        credit=64,
        link=["0x8001", 1],
        channels=[dict(status=0, params=[dict(type=0x10, max_text=1024)])],
        tlvs=[],
    ),
    **D_R,
)

p = be(1, 2) + b"\x01" + be(120, 2)
V(
    "V-SESSION-REJECT-001",
    "Request 1 rejected: busy, retry after 120 s",
    "discovery",
    disc(0x04, 8, R, I, p),
    p,
    dict(type="SESSION_REJECT", sequence=8, request_id=1, reason=1, retry_after=120),
    **D_R,
)
p = be(SID, 4) + b"\x00" + be(0, 2)
resume = V(
    "V-RESUME-001",
    "Resume session after link loss",
    "discovery",
    disc(0x05, 9, I, R, p),
    p,
    dict(type="RESUME", sequence=9, session_id=f"0x{SID:08X}", cause=0, transition_id=0),
    **D_I,
)
p = be(SID, 4) + b"\x00" + be(32, 2)
V(
    "V-RESUME-ACK-001",
    "Resumed, credit 32",
    "discovery",
    disc(0x06, 10, R, I, p),
    p,
    dict(type="RESUME_ACK", sequence=10, session_id=f"0x{SID:08X}", status=0, credit=32),
    **D_R,
)
p = be(SID, 4) + b"\x01" + be(0, 2)
V(
    "V-RESUME-ACK-UNKNOWN-001",
    "Responder lost state: unknown session",
    "discovery",
    disc(0x06, 11, R, I, p),
    p,
    dict(type="RESUME_ACK", sequence=11, session_id=f"0x{SID:08X}", status=1, credit=0),
    **D_R,
)

# ---------- session envelope ----------
p = be(5, 2) + be(0, 2) + be(0, 4)
probe = V(
    "V-LINK-PROBE-001",
    "Probe 5, no transition, no UTC, POLL",
    "session",
    sess(0x20, 0x02, 1, p),
    p,
    dict(
        type="LINK_PROBE", flags=dict(dir=0, poll=1), sequence=1, probe_id=5, transition_id=0, utc=0
    ),
    **S_I,
)
ts = int(datetime.datetime(2026, 11, 17, 12, 0, tzinfo=datetime.UTC).timestamp())
p = be(5, 2) + be(0, 2) + be(ts, 4) + bytes([(-7) & 0xFF]) + be(48, 2)
V(
    "V-LINK-PROBE-REPLY-001",
    "Reply to probe 5, UTC 2026-11-17T12:00:00Z, SNR -7 dB, credit 48",
    "session",
    sess(0x21, 0x01, 2, p),
    p,
    dict(
        type="LINK_PROBE_REPLY",
        flags=dict(dir=1, poll=0),
        sequence=2,
        probe_id=5,
        transition_id=0,
        utc=ts,
        snr_db=-7,
        credit=48,
    ),
    **S_R,
)
p = cs("SV1TEU/P")
V(
    "V-CALLSIGN-ID-001",
    "Identification with portable suffix",
    "session",
    sess(0x22, 0x00, 3, p),
    p,
    dict(type="CALLSIGN_ID", flags=dict(dir=0, poll=0), sequence=3, callsign="SV1TEU/P"),
    **S_I,
)
p = b"\x00" + cs(I)
disc_f = V(
    "V-DISCONNECT-001",
    "Normal disconnect by initiator",
    "session",
    sess(0x23, 0x02, 4, p),
    p,
    dict(type="DISCONNECT", flags=dict(dir=0, poll=1), sequence=4, reason=0, callsign=I),
    **S_I,
)
p = b"\x00"
V(
    "V-DISCONNECT-ACK-001",
    "Disconnect acknowledged",
    "session",
    sess(0x24, 0x01, 3, p),
    p,
    dict(type="DISCONNECT_ACK", flags=dict(dir=1, poll=0), sequence=3, reason=0),
    **S_R,
)
p = be(0x0005, 2) + b"\x31" + be(17, 2)
V(
    "V-ERROR-001",
    "Invalid record in RECORD_FRAGMENT seq 17",
    "session",
    sess(0x25, 0x01, 4, p),
    p,
    dict(
        type="ERROR", flags=dict(dir=1, poll=0), sequence=4, code=5, ref_type=0x31, ref_sequence=17
    ),
    **S_R,
)
p = b"\x02" + be(0x0001, 2) + b"\x01" + im_params
V(
    "V-CHANNEL-OPEN-001",
    "Initiator opens channel 2 for Pyrsos-IM v1",
    "session",
    sess(0x26, 0x02, 5, p),
    p,
    dict(
        type="CHANNEL_OPEN",
        flags=dict(dir=0, poll=1),
        sequence=5,
        channel=2,
        app="0x0001",
        version=1,
        params=[dict(type=0x10, max_text=4096)],
    ),
    **S_I,
)
p = b"\x02\x00" + im_params_r
V(
    "V-CHANNEL-OPEN-REPLY-001",
    "Channel 2 accepted, responder max text 1024",
    "session",
    sess(0x27, 0x01, 5, p),
    p,
    dict(
        type="CHANNEL_OPEN_REPLY",
        flags=dict(dir=1, poll=0),
        sequence=5,
        channel=2,
        status=0,
        params=[dict(type=0x10, max_text=1024)],
    ),
    **S_R,
)
p = b"\x02\x00"
V(
    "V-CHANNEL-CLOSE-001",
    "Close channel 2, normal",
    "session",
    sess(0x28, 0x00, 6, p),
    p,
    dict(type="CHANNEL_CLOSE", flags=dict(dir=0, poll=0), sequence=6, channel=2, reason=0),
    **S_I,
)

text = "ΓΕΙΑ 73".encode()
im_msg = b"\x01" + bytes.fromhex("0123456789ABCDEF") + be(ts, 4) + text
p = b"\x01" + be(0, 2) + im_msg
V(
    "V-RECORD-SINGLE-IM-001",
    "Channel 1 record 0: Pyrsos-IM MESSAGE UID 0123456789ABCDEF, 2026-11-17T12:00:00Z, 'ΓΕΙΑ 73'",
    "session",
    sess(0x30, 0x02, 0, p),
    p,
    dict(
        type="RECORD_SINGLE",
        flags=dict(dir=0, poll=1),
        sequence=0,
        channel=1,
        record_id=0,
        record_hex=im_msg.hex().upper(),
    ),
    **S_I,
)
frag = "Καλησπέρα από Αθήνα".encode()
p = b"\x01" + be(1, 2) + be(2, 2) + be(11, 2) + frag
V(
    "V-RECORD-FRAGMENT-001",
    "Channel 1 record 1 fragment 2 of 11",
    "session",
    sess(0x31, 0x00, 7, p),
    p,
    dict(
        type="RECORD_FRAGMENT",
        flags=dict(dir=0, poll=0),
        sequence=7,
        channel=1,
        record_id=1,
        index=2,
        count=11,
        fragment_hex=frag.hex().upper(),
    ),
    **S_I,
)
report = b"QTH ATHENS QTH ATHENS QTH ATHENS 73 73 73"
# Raw DEFLATE, RFC 1951: one of the ways to pack it, and any receiver reads every way.
shorter = bytes.fromhex("0B0CF150700CF170F50B5608C4CA3437862000")
p = b"\x01" + be(2, 2) + shorter
V(
    "V-RECORD-PACKED-SINGLE-001",
    "Channel 1 record 2, packed: 'QTH ATHENS QTH ATHENS QTH ATHENS 73 73 73'",
    "session",
    sess(0x30, 0x06, 9, p),
    p,
    dict(
        type="RECORD_SINGLE",
        flags=dict(dir=0, poll=1, packed=1),
        sequence=9,
        channel=1,
        record_id=2,
        record_hex=shorter.hex().upper(),
        unpacked_hex=report.hex().upper(),
    ),
    **S_I,
)
p = b"\x01" + be(3, 2) + be(1, 2) + be(2, 2) + shorter[9:]
V(
    "V-RECORD-PACKED-FRAGMENT-001",
    "Channel 1 record 3 fragment 1 of 2 of a packed record",
    "session",
    sess(0x31, 0x04, 10, p),
    p,
    dict(
        type="RECORD_FRAGMENT",
        flags=dict(dir=0, poll=0, packed=1),
        sequence=10,
        channel=1,
        record_id=3,
        index=1,
        count=2,
        fragment_hex=shorter[9:].hex().upper(),
    ),
    **S_I,
)
p = be(64, 2) + b"\x01" + b"\x01" + be(0, 2) + b"\x02"
V(
    "V-RECORD-ACK-ACCEPTED-001",
    "Credit 64; channel 1 record 0 ACCEPTED",
    "session",
    sess(0x32, 0x01, 0, p),
    p,
    dict(
        type="RECORD_ACK",
        flags=dict(dir=1, poll=0),
        sequence=0,
        credit=64,
        entries=[dict(channel=1, record_id=0, status="ACCEPTED")],
    ),
    **S_R,
)
p = be(60, 2) + b"\x01" + b"\x01" + be(1, 2) + b"\x00" + be(0, 2) + b"\x02" + b"\xff\x07"
V(
    "V-RECORD-ACK-PARTIAL-001",
    "Credit 60; channel 1 record 1 PARTIAL base 0 bitmap FF07 (fragments 0-10)",
    "session",
    sess(0x32, 0x01, 1, p),
    p,
    dict(
        type="RECORD_ACK",
        flags=dict(dir=1, poll=0),
        sequence=1,
        credit=60,
        entries=[dict(channel=1, record_id=1, status="PARTIAL", base=0, held=list(range(11)))],
    ),
    **S_R,
)
p = (
    be(40, 2)
    + b"\x03"
    + b"\x01"
    + be(2, 2)
    + b"\x01"
    + b"\x01"
    + be(3, 2)
    + b"\x03"
    + b"\x84"
    + b"\x01"
    + be(4, 2)
    + b"\x00"
    + be(8, 2)
    + b"\x01"
    + b"\x05"
)
V(
    "V-RECORD-ACK-MULTI-001",
    "Credit 40; record 2 RECEIVED; record 3 REJECTED 0x84 (retryable); record 4 PARTIAL base 8 bitmap 05 (fragments 8,10)",
    "session",
    sess(0x32, 0x01, 2, p),
    p,
    dict(
        type="RECORD_ACK",
        flags=dict(dir=1, poll=0),
        sequence=2,
        credit=40,
        entries=[
            dict(channel=1, record_id=2, status="RECEIVED"),
            dict(channel=1, record_id=3, status="REJECTED", reason="0x84"),
            dict(channel=1, record_id=4, status="PARTIAL", base=8, held=[8, 10]),
        ],
    ),
    **S_R,
)
p = b"\x01" + be(3, 2)
V(
    "V-RECORD-CANCEL-001",
    "Cancel channel 1 record 3",
    "session",
    sess(0x33, 0x02, 8, p),
    p,
    dict(type="RECORD_CANCEL", flags=dict(dir=0, poll=1), sequence=8, channel=1, record_id=3),
    **S_I,
)
p = b"\x80" + b"T=21.5C"
V(
    "V-DATAGRAM-001",
    "Datagram on responder channel 128",
    "session",
    sess(0x34, 0x01, 6, p),
    p,
    dict(
        type="DATAGRAM",
        flags=dict(dir=1, poll=0),
        sequence=6,
        channel=128,
        payload_hex=b"T=21.5C".hex().upper(),
    ),
    **S_R,
)

# QSY
p = be(1, 2) + be(30, 2) + b"\x02" + be(14_105_000, 4) + be(3, 2) + be(14_108_000, 4) + be(3, 2)
V(
    "V-QSY-PROPOSE-001",
    "Transition 1, evaluation 3.0 s, candidates 14.105 MHz and 14.108 MHz (channel profile 3)",
    "session",
    sess(0x40, 0x02, 9, p),
    p,
    dict(
        type="QSY_PROPOSE",
        flags=dict(dir=0, poll=1),
        sequence=9,
        transition_id=1,
        eval_window_100ms=30,
        candidates=[
            dict(dial_hz=14105000, channel_profile=3),
            dict(dial_hz=14108000, channel_profile=3),
        ],
    ),
    **S_I,
)
p = be(1, 2) + b"\x01"
V(
    "V-QSY-ACCEPT-001",
    "Accept candidate 1",
    "session",
    sess(0x41, 0x01, 7, p),
    p,
    dict(type="QSY_ACCEPT", flags=dict(dir=1, poll=0), sequence=7, transition_id=1, index=1),
    **S_R,
)
p = be(1, 2) + b"\x02"
V(
    "V-QSY-REJECT-001",
    "Reject: channel occupied",
    "session",
    sess(0x42, 0x01, 8, p),
    p,
    dict(type="QSY_REJECT", flags=dict(dir=1, poll=0), sequence=8, transition_id=1, reason=2),
    **S_R,
)
p = be(1, 2) + b"\x01" + be(450, 2) + be(600, 2) + b"\x02"
V(
    "V-QSY-COMMIT-001",
    "Commit candidate 1, delay 45.0 s, confirmation 60.0 s, 2 retries left",
    "session",
    sess(0x43, 0x02, 10, p),
    p,
    dict(
        type="QSY_COMMIT",
        flags=dict(dir=0, poll=1),
        sequence=10,
        transition_id=1,
        index=1,
        remaining_delay_100ms=450,
        confirmation_window_100ms=600,
        retries_remaining=2,
    ),
    **S_I,
)
p = be(1, 2) + b"\x01"
V(
    "V-QSY-COMMIT-ACK-001",
    "Commit acknowledged",
    "session",
    sess(0x44, 0x01, 9, p),
    p,
    dict(type="QSY_COMMIT_ACK", flags=dict(dir=1, poll=0), sequence=9, transition_id=1, index=1),
    **S_R,
)


# ---------- invalid vectors ----------
def flip_crc(f):
    return f[:-1] + bytes([f[-1] ^ 0x01])


X("X-CRC-001", "Probe with last CRC byte flipped", flip_crc(probe), "discard", "5.4 step 2")
X(
    "X-VERSION-001",
    "Probe with Version 0x02 (valid CRC)",
    sess(0x20, 0x02, 1, be(5, 2) + be(0, 2) + be(0, 4), version=0x02),
    "discard silently",
    "5.4 step 3",
)
X(
    "X-TYPE-001",
    "Session frame with unassigned type 0x2F",
    sess(0x2F, 0x00, 1, b""),
    "discard",
    "5.4 step 4",
)
X("X-TYPE-ENVELOPE-001", "Type 0x00 (invalid)", sess(0x00, 0x00, 1, b""), "discard", "5.5")
X(
    "X-FLAG-001",
    "Probe with flag bit 2 set, which is for record data only",
    sess(0x20, 0x06, 1, be(5, 2) + be(0, 2) + be(0, 4)),
    "discard",
    "5.3, 5.4 step 5",
)
X(
    "X-FLAG-002",
    "Record with reserved flag bit 3 set",
    sess(0x30, 0x08, 1, b"\x01" + be(0, 2) + b"x"),
    "discard",
    "5.3, 5.4 step 5",
)
X(
    "X-FLAG-DISC-001",
    "Beacon with discovery flag bit 0 set",
    disc(0x01, 1, I, None, beacon[13:-4], flags=0x01),
    "discard",
    "5.3",
)
X(
    "X-SHORT-001",
    "Session frame shorter than envelope + CRC",
    bytes([1, 0x20, 0]) + be(SID, 4),
    "discard",
    "5.4 step 1",
)
X(
    "X-TRAILING-001",
    "RESUME with one extra payload byte",
    disc(0x05, 9, I, R, be(SID, 4) + b"\x00" + be(0, 2) + b"\x00"),
    "discard",
    "5.4 step 8",
)
X(
    "X-TRUNC-001",
    "LINK_PROBE missing UTC bytes",
    sess(0x20, 0x02, 1, be(5, 2) + be(0, 2)),
    "discard",
    "5.4 step 8",
)
X(
    "X-CALLSIGN-LOWER-001",
    "Beacon from lowercase sv1teu",
    disc(0x01, 1, "sv1teu", None, beacon[13:-4]),
    "discard",
    "4.1",
)
X(
    "X-CALLSIGN-LONG-001",
    "Beacon from 13-character callsign",
    disc(0x01, 1, "SV1TEU/PABCDE", None, beacon[13:-4]),
    "discard",
    "4.1",
)
X(
    "X-CALLSIGN-SLASH-001",
    "Beacon from SV1TEU//P",
    disc(0x01, 1, "SV1TEU//P", None, beacon[13:-4]),
    "discard",
    "4.1",
)
X(
    "X-CALLSIGN-EDGE-001",
    "Beacon from /SV1TEU",
    disc(0x01, 1, "/SV1TEU", None, beacon[13:-4]),
    "discard",
    "4.1",
)
X(
    "X-BROADCAST-001",
    "SESSION_REQUEST with destination length 0",
    disc(0x02, 2, I, None, req[19:-4]),
    "discard",
    "5.1",
)
bp = b"\x00" + be(2, 2) + be(3600, 2) + be(1, 2)
X(
    "X-BEACON-NOLINK-001",
    "Beacon without mandatory Link profiles TLV",
    disc(0x01, 1, I, None, bp + tl_loc),
    "discard",
    "6.1",
)
X(
    "X-BEACON-EMPTYLINK-001",
    "Beacon whose only Link profiles TLV lists no profile",
    disc(0x01, 1, I, None, bp + tlv(0x02, b"") + tl_loc),
    "discard",
    "6.1",
)
X(
    "X-BEACON-TTL0-001",
    "Beacon with presence TTL 0",
    disc(0x01, 1, I, None, b"\x00" + be(2, 2) + be(0, 2) + be(1, 2) + tl_link),
    "discard",
    "6.1",
)
X(
    "X-TLV-CRIT-001",
    "Beacon with unknown critical TLV 0xC5",
    disc(0x01, 1, I, None, bp + tl_link + tlv(0xC5, b"\x00")),
    "discard",
    "5.7",
)
V(
    "V-TLV-OPTIONAL-001",
    "Beacon with unknown optional TLV 0x45 (skipped)",
    "discovery",
    disc(0x01, 3, I, None, bp + tl_link + tlv(0x45, b"\xaa\xbb")),
    bp + tl_link + tlv(0x45, b"\xaa\xbb"),
    dict(
        type="BEACON",
        sequence=3,
        status=0,
        capabilities=2,
        presence_ttl=3600,
        channel_profile=1,
        tlvs=[
            dict(type=2, link_profiles=[["0x8001", 1]]),
            dict(type=0x45, skipped=True, value_hex="AABB"),
        ],
    ),
    source=I,
    destination=None,
)
X(
    "X-TLV-OVERRUN-001",
    "Beacon whose last TLV length runs past the payload",
    disc(0x01, 1, I, None, bp + tl_link + bytes([0x01, 9]) + b"KM18"),
    "discard",
    "5.7",
)
X(
    "X-LOCATOR-001",
    "Beacon with locator KZ18 (Z outside A-R)",
    disc(0x01, 1, I, None, bp + tl_link + tlv(0x01, b"KZ18")),
    "discard",
    "5.7",
)
X(
    "X-LOCATOR-002",
    "Beacon with 5-character locator",
    disc(0x01, 1, I, None, bp + tl_link + tlv(0x01, b"KM18U")),
    "discard",
    "5.7",
)
X(
    "X-SESSION-HALF-001",
    "SESSION_ACCEPT with responder half 0x0000",
    disc(
        0x03,
        7,
        R,
        I,
        be(1, 2)
        + be(0x3A7C0000, 4)
        + be(2, 2)
        + be(4096, 4)
        + be(64, 2)
        + be(0x8001, 2)
        + b"\x01"
        + b"\x01"
        + b"\x00\x00",
    ),
    "initiator fails setup",
    "4.2",
)
X(
    "X-REQUEST-ID-001",
    "SESSION_REQUEST with Request ID 0",
    disc(0x02, 2, I, R, be(0, 2) + req[21:-4]),
    "discard",
    "6.3",
)
X(
    "X-FRAG-COUNT-001",
    "RECORD_FRAGMENT with count 1",
    sess(0x31, 0x00, 7, b"\x01" + be(1, 2) + be(0, 2) + be(1, 2) + b"x"),
    "discard",
    "7.2",
)
X(
    "X-FRAG-INDEX-001",
    "RECORD_FRAGMENT with index equal to count",
    sess(0x31, 0x00, 7, b"\x01" + be(1, 2) + be(11, 2) + be(11, 2) + b"x"),
    "discard",
    "7.2",
)
X(
    "X-FRAG-EMPTY-001",
    "RECORD_FRAGMENT with no fragment bytes",
    sess(0x31, 0x00, 7, b"\x01" + be(1, 2) + be(0, 2) + be(2, 2)),
    "discard",
    "7.2",
)
X(
    "X-RECORD-EMPTY-001",
    "RECORD_SINGLE with no record bytes",
    sess(0x30, 0x00, 7, b"\x01" + be(0, 2)),
    "discard",
    "7.2",
)
X(
    "X-CHANNEL-0-001",
    "RECORD_SINGLE on channel 0",
    sess(0x30, 0x00, 7, b"\x00" + be(0, 2) + b"x"),
    "discard; ERROR 0x0003",
    "7.1",
)
X(
    "X-ACK-COUNT-001",
    "RECORD_ACK with entry count 0",
    sess(0x32, 0x01, 1, be(64, 2) + b"\x00"),
    "discard",
    "7.4",
)
X(
    "X-ACK-BITMAP-001",
    "RECORD_ACK PARTIAL with bitmap length 0",
    sess(0x32, 0x01, 1, be(64, 2) + b"\x01" + b"\x01" + be(1, 2) + b"\x00" + be(0, 2) + b"\x00"),
    "discard",
    "7.4",
)
X(
    "X-ACK-STATUS-001",
    "RECORD_ACK with status 7",
    sess(0x32, 0x01, 1, be(64, 2) + b"\x01" + b"\x01" + be(1, 2) + b"\x07"),
    "discard",
    "7.4",
)
X(
    "X-DISCONNECT-CALLSIGN-001",
    "DISCONNECT with callsign length 13",
    sess(0x23, 0x02, 4, b"\x00" + bytes([13]) + b"SV1TEU/PABCDE"),
    "discard",
    "4.1",
)
X(
    "X-QSY-COUNT-001",
    "QSY_PROPOSE with 4 candidates",
    sess(0x40, 0x02, 9, be(1, 2) + be(30, 2) + b"\x04" + (be(14105000, 4) + be(3, 2)) * 4),
    "discard",
    "12.2",
)
X(
    "X-QSY-TID-001",
    "QSY_PROPOSE with transition ID 0",
    sess(0x40, 0x02, 9, be(0, 2) + be(30, 2) + b"\x01" + be(14105000, 4) + be(3, 2)),
    "discard",
    "12.2",
)

# ---------- Pyrsos-IM record vectors (record bytes, no envelope) ----------
im_valid = [
    dict(
        id="IM-MESSAGE-001",
        description="MESSAGE, UID 0123456789ABCDEF, created 2026-11-17T12:00:00Z, text 'ΓΕΙΑ 73'",
        record_hex=im_msg.hex().upper(),
        fields=dict(im_type=1, uid="0123456789ABCDEF", created=ts, text="ΓΕΙΑ 73"),
    )
]
im_invalid = [
    dict(
        id="IM-X-UTF8-001",
        description="Invalid UTF-8 (lone continuation byte)",
        record_hex=(b"\x01" + bytes(8) + be(ts, 4) + b"\x80").hex().upper(),
        expected_reject="0x10",
    ),
    dict(
        id="IM-X-OVERLONG-001",
        description="Overlong UTF-8 encoding of '/'",
        record_hex=(b"\x01" + bytes(8) + be(ts, 4) + b"\xc0\xaf").hex().upper(),
        expected_reject="0x10",
    ),
    dict(
        id="IM-X-SURROGATE-001",
        description="UTF-8 encoded surrogate U+D800",
        record_hex=(b"\x01" + bytes(8) + be(ts, 4) + b"\xed\xa0\x80").hex().upper(),
        expected_reject="0x10",
    ),
    dict(
        id="IM-X-TYPE-001",
        description="Unknown IM type 0x07",
        record_hex=(b"\x07" + bytes(12) + b"x").hex().upper(),
        expected_reject="0x11",
    ),
    dict(
        id="IM-X-EMPTY-001",
        description="MESSAGE with empty text",
        record_hex=(b"\x01" + bytes(8) + be(ts, 4)).hex().upper(),
        expected_reject="0x13",
    ),
    dict(
        id="IM-X-SHORT-001",
        description="MESSAGE shorter than its fixed fields",
        record_hex=(b"\x01" + bytes(5)).hex().upper(),
        expected_reject="0x11",
    ),
]


# ---------- behaviour vectors: anti-replay window (W = 64) ----------
def window_run(W, seqs):
    highest, bitmap, out = None, 0, []
    for s in seqs:
        if highest is None:
            highest, bitmap = s, 1
            out.append("accept")
            continue
        d = (s - highest) % 65536
        if 0 < d < 32768:
            bitmap = ((bitmap << d) | 1) & ((1 << W) - 1)
            highest = s
            out.append("accept")
        else:
            back = (65536 - d) % 65536
            if back < W and (bitmap >> back) & 1:
                out.append("duplicate")
            elif back < W:
                bitmap |= 1 << back
                out.append("accept")
            else:
                out.append("stale")
    return out


wseqs = [0, 1, 1, 5, 3, 3, 70, 6, 7, 69, 65535, 200, 135, 136]
wrap = [65530, 65535, 0, 65534, 65535, 1]
window_vectors = [
    dict(id="W-001", window=64, sequences=wseqs, expected=window_run(64, wseqs)),
    dict(id="W-WRAP-001", window=64, sequences=wrap, expected=window_run(64, wrap)),
]

compare_vectors = [
    dict(a=a, b=b, lower=min(a.encode(), b.encode()).decode())
    for a, b in [
        ("QD1ABC", "SV1TEU"),
        ("SV1", "QS1A"),
        ("SV1TEU", "SV1TEU/P"),
        ("DL/SV1TEU", "SV1TEU"),
        ("9A1A", "Q1A"),
    ]
]

doc = dict(
    spec="Pyrsos Protocol Specification v1.0",
    wire_version=1,
    licence="CC BY-SA 4.0",
    generated_by="vectors/generate_vectors.py (independent of the pyrsos codec)",
    crc32c_check=dict(input_ascii="123456789", crc="E3069283"),
    context=dict(
        initiator=I,
        responder=R,
        session_id=f"{SID:08X}",
        link_profile="0x8001 v1 (Pyrsos-SIM)",
        note="Discovery-envelope sequences shown are per source station and arbitrary; session sequences are per direction.",
    ),
    frames_valid=valid,
    frames_invalid=invalid,
    im_records_valid=im_valid,
    im_records_invalid=im_invalid,
    anti_replay=window_vectors,
    callsign_order=compare_vectors,
)
with open(pathlib.Path(__file__).with_name("pyrsos-v1-vectors.json"), "w", encoding="utf-8") as f:
    json.dump(doc, f, indent=2, ensure_ascii=False)
print(
    len(valid),
    "valid,",
    len(invalid),
    "invalid frames;",
    len(im_valid) + len(im_invalid),
    "IM;",
    window_vectors,
)
