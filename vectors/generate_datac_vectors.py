#!/usr/bin/env python3
# SPDX-License-Identifier: CC-BY-SA-4.0
"""Generator of the Pyrsos-DATAC block vectors (docs/profiles/pyrsos-datac.md).

Deliberately independent of the pyrsos package: every block is built by hand
from section 3 of the profile, around frames of pyrsos-v1-vectors.json.
Licence: CC BY-SA 4.0 (same as the specification).
"""

import json
import pathlib

HERE = pathlib.Path(__file__).parent
SIZE = {0: 126, 1: 510, 2: 54, 3: 30, 4: 54, 5: 30}
SESSION = bytes.fromhex("3A7C51E2")

core = json.loads((HERE / "pyrsos-v1-vectors.json").read_text(encoding="utf-8"))
FRAMES = {v["id"]: bytes.fromhex(v["frame_hex"]) for v in core["frames_valid"]}
BEACON = FRAMES["V-BEACON-001"]
REQUEST = FRAMES["V-SESSION-REQUEST-001"]
FRAGMENT = FRAMES["V-RECORD-FRAGMENT-001"]
# Bytes only: a block does not look inside the frames it carries.
FULL = [bytes((first + i) % 256 for i in range(124)) for first in (1, 2, 3, 4)]


def frame(data):
    return bytes([len(data)]) + data


def rate(code, transaction, current, requested):
    return bytes([code, 7]) + SESSION + bytes([transaction, current, requested])


def block(mode, *parts):
    return (b"\x51" + b"".join(parts)).ljust(SIZE[mode], b"\x00")


def part(code, data):
    """A part of a longer frame; the last one says its length."""
    length = bytes([len(data)]) if code == 0x7F else b""
    return bytes([code]) + length + data


def shown(data):
    return data.hex().upper()


def f(data):
    return {"frame_hex": shown(data)}


def p(name, data):
    return {"part": name.split("-")[0], "data_hex": shown(data)}


def r(kind, transaction, current, requested):
    return {
        "rate": kind,
        "session_id": shown(SESSION),
        "transaction": transaction,
        "current_mode": current,
        "requested_mode": requested,
    }


valid = [
    ("D-BEACON", "One frame, padded", 0, block(0, frame(BEACON)), [f(BEACON)]),
    ("D-FULL-0", "The longest frame fills mode 0", 0, block(0, frame(FULL[0])), [f(FULL[0])]),
    ("D-SHORTEST", "A frame of 1 byte", 0, block(0, frame(b"\x07")), [f(b"\x07")]),
    (
        "D-FULL-1",
        "Four frames of the longest size in mode 1",
        1,
        block(1, *map(frame, FULL)),
        [f(x) for x in FULL],
    ),
    (
        "D-NO-PADDING",
        "A rate item beside four such frames fills mode 1",
        1,
        block(1, *map(frame, FULL), rate(0x81, 7, 0, 1)),
        [*(f(x) for x in FULL), r("REQUEST", 7, 0, 1)],
    ),
    (
        "D-MIXED",
        "Frames of different lengths keep their order",
        1,
        block(1, frame(FRAGMENT), frame(REQUEST), frame(FRAGMENT)),
        [f(FRAGMENT), f(REQUEST), f(FRAGMENT)],
    ),
    ("D-RATE-REQUEST", "On its own", 0, block(0, rate(0x81, 1, 0, 1)), [r("REQUEST", 1, 0, 1)]),
    (
        "D-RATE-IN-FRONT",
        "A rate item in front of a frame",
        0,
        block(0, rate(0x82, 1, 0, 1), frame(FRAGMENT)),
        [r("CONFIRM", 1, 0, 1), f(FRAGMENT)],
    ),
    (
        "D-RATE-CONFIRM",
        "Transaction 255, behind a frame",
        0,
        block(0, frame(FRAGMENT), rate(0x82, 255, 1, 0)),
        [f(FRAGMENT), r("CONFIRM", 255, 1, 0)],
    ),
    (
        "D-UNKNOWN-CONTROL",
        "Unknown link control items are skipped",
        0,
        block(0, b"\x80\x00", b"\xff\x03\x01\x02\x03", frame(BEACON)),
        [f(BEACON)],
    ),
    ("D-ONLY-UNKNOWN", "Nothing known in it", 0, block(0, b"\x84\x01\x00"), []),
    (
        "D-CONTROL-FILLS",
        "An unknown item up to the last byte",
        0,
        b"\x51\x90\x7b" + b"\xaa" * 123,
        [],
    ),
    ("D-BEACON-4", "The same beacon in mode 4", 4, block(4, frame(BEACON)), [f(BEACON)]),
    ("D-FULL-4", "52 bytes fill mode 4", 4, block(4, frame(FULL[0][:52])), [f(FULL[0][:52])]),
    ("D-FULL-5", "28 bytes fill mode 5", 5, block(5, frame(FULL[0][:28])), [f(FULL[0][:28])]),
    (
        "D-TWO-FRAMES-5",
        "Two short frames in mode 5",
        5,
        block(5, frame(FULL[0][:10]), frame(FULL[1][:12])),
        [f(FULL[0][:10]), f(FULL[1][:12])],
    ),
    (
        "D-RATE-4",
        "A frame with a confirmation and a request in mode 4",
        4,
        block(4, frame(FULL[0][:30]), rate(0x82, 3, 0, 1), rate(0x81, 4, 1, 0)),
        [f(FULL[0][:30]), r("CONFIRM", 3, 0, 1), r("REQUEST", 4, 1, 0)],
    ),
    ("D-BEACON-2", "The beacon in mode 2", 2, block(2, frame(BEACON)), [f(BEACON)]),
    ("D-FULL-3", "28 bytes fill mode 3", 3, block(3, frame(FULL[0][:28])), [f(FULL[0][:28])]),
    *(
        (f"D-PART-{name}", about, 2, block(2, part(code, data)), [p(name, data)])
        for name, about, code, data in (
            ("FIRST", "The first 52 bytes of a frame of 124", 0x7D, FULL[0][:52]),
            ("MIDDLE", "The next 52", 0x7E, FULL[0][52:104]),
            ("LAST", "The last 20", 0x7F, FULL[0][104:]),
            ("LAST-FULL", "The longest last part", 0x7F, FULL[0][:51]),
            ("LAST-EMPTY", "The part before it was the end", 0x7F, b""),
        )
    ),
]

flipped = bytearray(block(0, frame(BEACON)))
flipped[-1] = 1
invalid = [
    ("DX-FORMAT", "Another format byte", 0, b"\x50" + block(0, frame(BEACON))[1:]),
    ("DX-EMPTY", "No item", 0, block(0)),
    ("DX-SHORT", "A byte is missing", 0, block(0, frame(BEACON))[:-1]),
    ("DX-LONG", "A byte too many", 0, block(0, frame(BEACON)) + b"\x00"),
    ("DX-WRONG-MODE", "A block of mode 0 in mode 1", 1, block(0, frame(BEACON))),
    ("DX-PADDING", "The last padding byte is not zero", 0, bytes(flipped)),
    ("DX-LENGTH-125", "A frame longer than the MTU", 1, block(1, b"\x7d" + b"\x01" * 125)),
    ("DX-LENGTH-127", "A frame longer than the MTU", 1, block(1, b"\x7f" + b"\x01" * 127)),
    (
        "DX-FRAME-CUT",
        "The second frame ends behind the block",
        0,
        block(0, frame(FULL[0][:100]), b"\x19" + b"\x01" * 24),
    ),
    (
        "DX-CONTROL-CUT",
        "An unknown item ends behind the block",
        0,
        block(0, frame(BEACON), b"\x90\xff"),
    ),
    (
        "DX-CONTROL-NO-LENGTH",
        "A link control item in the last byte",
        0,
        block(0, frame(FULL[0][:123]), b"\x81"),
    ),
    ("DX-RATE-SHORT", "A rate item of 6 bytes", 0, block(0, b"\x81\x06" + SESSION + b"\x01\x01")),
    (
        "DX-RATE-LONG",
        "A rate item of 8 bytes",
        0,
        block(0, b"\x82\x08" + SESSION + b"\x01\x00\x01\x00"),
    ),
    ("DX-RATE-CURRENT", "Unknown current mode", 0, block(0, rate(0x81, 1, 2, 1))),
    (
        "DX-RATE-REQUESTED",
        "Unknown requested mode behind a good frame",
        0,
        block(0, frame(BEACON), rate(0x81, 1, 0, 2)),
    ),
    ("DX-RATE-SHORT-MODE", "Mode 4 is not in the ladder", 0, block(0, rate(0x81, 1, 0, 4))),
    ("DX-RATE-FROM-SHORT", "Mode 5 is not in the ladder", 4, block(4, rate(0x82, 1, 5, 1))),
    ("DX-SIZE-4", "A block of mode 5 in mode 4", 4, block(5, frame(FULL[0][:28]))),
    ("DX-SIZE-5", "A block of mode 4 in mode 5", 5, block(4, frame(BEACON))),
    ("DX-PART-0", "Parts belong to mode 2 alone", 0, block(0, part(0x7D, FULL[0][:52]))),
    ("DX-PART-4", "Parts belong to mode 2 alone", 4, block(4, part(0x7F, FULL[0][:20]))),
    ("DX-PART-LAST-LONG", "Longer than its block", 2, b"\x51\x7f\x34" + b"\x01" * 51),
    ("DX-PART-PADDING", "Something after the last part", 2, block(2, part(0x7F, b"\x01"), b"\x01")),
    ("DX-FRAME-CUT-5", "29 bytes do not fit mode 5", 5, b"\x51\x1d" + b"\x01" * 28),
]

# Frames in parts (section 3): each part in a burst of mode 2, and when that burst ended.
BURST_MS = 5390
LONG = FULL[0]
FIRST, MIDDLE, LAST = (0x7D, LONG[:52]), (0x7E, LONG[52:104]), (0x7F, LONG[104:])
OTHER = FULL[1]
parts = [
    ("DP-THREE", "A frame of 124 bytes", [(FIRST, 0), (MIDDLE, 1), (LAST, 2)], [LONG]),
    ("DP-TWO", "A frame of 80 bytes", [(FIRST, 0), ((0x7F, LONG[52:80]), 1)], [LONG[:80]]),
    (
        "DP-SLACK",
        "The second burst is reported 300 ms late",
        [(FIRST, 0), ((0x7F, LONG[52:80]), 1, 300)],
        [LONG[:80]],
    ),
    (
        "DP-AGAIN",
        "The last part was lost, and the frame comes again",
        [(FIRST, 0), (MIDDLE, 1), (FIRST, 4), (MIDDLE, 5), (LAST, 6)],
        [LONG],
    ),
    (
        "DP-ONE-AFTER-ANOTHER",
        "Two frames, one after the other",
        [(FIRST, 0), ((0x7F, LONG[52:80]), 1), ((0x7D, OTHER[:52]), 2), ((0x7F, OTHER[52:90]), 3)],
        [LONG[:80], OTHER[:90]],
    ),
    ("DPX-FIRST-LOST", "The first burst was lost", [(MIDDLE, 1), (LAST, 2)], []),
    ("DPX-MIDDLE-LOST", "The middle one was lost", [(FIRST, 0), (LAST, 2)], []),
    ("DPX-LAST-LOST", "The last one was lost", [(FIRST, 0), (MIDDLE, 1)], []),
    ("DPX-PAUSE", "A pause before the last", [(FIRST, 0), (MIDDLE, 1), (LAST, 2, 1000)], []),
    ("DPX-LAST-ALONE", "A last part alone", [(LAST, 0)], []),
    (
        "DPX-FOUR",
        "More parts than a frame can have",
        [(FIRST, 0), (MIDDLE, 1), (MIDDLE, 2), (LAST, 3)],
        [],
    ),
]


def burst(sent, number, late_ms=0):
    return {"block_hex": shown(block(2, part(*sent))), "end_ms": (number + 1) * BURST_MS + late_ms}


doc = {
    "profile": "Pyrsos-DATAC 0x0001 v1",
    "licence": "CC BY-SA 4.0",
    "generated_by": "vectors/generate_datac_vectors.py (independent of the pyrsos package)",
    "blocks_valid": [
        {"id": i, "description": d, "mode": m, "block_hex": shown(b), "items": items}
        for i, d, m, b, items in valid
    ],
    "blocks_invalid": [
        {"id": i, "description": d, "mode": m, "block_hex": shown(b)} for i, d, m, b in invalid
    ],
    "parts": [
        {
            "id": i,
            "description": d,
            "bursts": [burst(*b) for b in bursts],
            "frames_hex": [shown(x) for x in frames],
        }
        for i, d, bursts, frames in parts
    ],
}
with open(HERE / "pyrsos-datac-vectors.json", "w", encoding="utf-8") as out:
    json.dump(doc, out, indent=2, ensure_ascii=False)
    out.write("\n")
print(len(valid), "valid,", len(invalid), "invalid blocks;", len(parts), "cases of parts")
