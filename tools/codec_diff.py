# SPDX-License-Identifier: AGPL-3.0-or-later
"""Differential test of the two codecs (T0.4, decision 0047).

Mutates the golden frames (changed, removed and inserted bytes, swapped types,
mostly with a fixed CRC so the mutation reaches the parser) and decodes every
result with the Python codec and with the Rust codec's `decode_lines` example.
Both must agree on every input: the same verdict (accepted, discarded, or ERROR
with the same code) and, when accepted, the same bytes encoded again. Any
disagreement is printed and the exit status is 1.

    cargo build --release --example decode_lines --manifest-path rust/pyrsos-codec/Cargo.toml
    uv run python tools/codec_diff.py --cases 20000 --seed 1
"""

from __future__ import annotations

import argparse
import json
import random
import subprocess
import sys
from pathlib import Path

from pyrsos.codec import DecodeContext, DecodeError, decode_frame, encode_frame
from pyrsos.codec.crc32c import crc32c

ROOT = Path(__file__).resolve().parents[1]
VECTORS = ROOT / "vectors" / "pyrsos-v1-vectors.json"
RUST = ROOT / "rust" / "pyrsos-codec" / "target" / "release" / "examples" / "decode_lines"
CTX = DecodeContext(mtu=256, discovery_max=128)  # Pyrsos-SIM (spec A.1)
TYPES = [*range(0x01, 0x07), *range(0x20, 0x29), *range(0x30, 0x35), *range(0x40, 0x45)]


def mutations(seed: int, count: int) -> list[bytes]:
    data = json.loads(VECTORS.read_text(encoding="utf-8"))
    frames = [bytes.fromhex(v["frame_hex"]) for v in data["frames_valid"] + data["frames_invalid"]]
    rng = random.Random(seed)
    out = []
    for _ in range(count):
        b = bytearray(rng.choice(frames))
        for _ in range(rng.randint(1, 4)):
            op = rng.random()
            if op < 0.5:
                b[rng.randrange(len(b))] = rng.randrange(256)
            elif op < 0.7 and len(b) > 14:
                del b[rng.randrange(7, len(b) - 4)]
            elif op < 0.9:
                b.insert(rng.randrange(7, max(8, len(b) - 4)), rng.randrange(256))
            else:
                b[1] = rng.choice(TYPES)
        if rng.random() < 0.9 and len(b) >= 4:  # most with a valid CRC
            b[-4:] = crc32c(bytes(b[:-4])).to_bytes(4, "big")
        out.append(bytes(b))
    return out


def python_verdict(frame: bytes) -> str:
    try:
        decoded = decode_frame(frame, CTX)
    except DecodeError as e:
        return "ERR discard" if e.action.name != "ERROR" else f"ERR error:{e.error_code:#06x}"
    try:
        return "OK " + encode_frame(decoded).hex().upper()
    except ValueError:
        # Decodes, but a station must never send it, such as profile ID 0x0000
        # (spec 5.8, decision 0081): both codecs must agree on that too.
        return "OK not-sendable"


def rust_verdicts(frames: list[bytes]) -> list[str]:
    lines = "".join(f.hex().upper() + "\n" for f in frames)
    done = subprocess.run([str(RUST)], input=lines, capture_output=True, text=True, check=True)
    # The Rust line also names the rule; the verdict is what both must share.
    return [" ".join(r.split()[:2]) for r in done.stdout.splitlines()]


def main() -> int:
    parser = argparse.ArgumentParser(description="Differential test of the two codecs")
    parser.add_argument("--cases", type=int, default=20_000)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    frames = mutations(args.seed, args.cases)
    rust = rust_verdicts(frames)
    disagreements = [
        (f, py, rs) for f, rs in zip(frames, rust, strict=True) if (py := python_verdict(f)) != rs
    ]
    accepted = sum(1 for r in rust if r.startswith("OK"))
    print(f"{len(frames)} mutated frames, {accepted} accepted: {len(disagreements)} disagreements")
    for f, py, rs in disagreements[:20]:
        print(f"  {f.hex().upper()}\n    Python: {py[:70]}\n    Rust:   {rs[:70]}")
    return 1 if disagreements else 0


if __name__ == "__main__":
    sys.exit(main())
