# SPDX-License-Identifier: AGPL-3.0-or-later
"""The DATAC modes over the audio channel, against their published results (T7.2).

The codec2 project publishes, for each mode, how many of 100 packets arrive at a
stated signal-to-noise ratio over two paths 2 ms apart with a Doppler spread of
0.7 Hz (decision 0111). ``python -m tests.datac_bench 1000`` prints the table of
the decision note, 1,000 bursts for each figure.
"""

import random
import sys

from pyrsos.adapters.datac.codec2 import SAMPLE_BYTES, SAMPLE_RATE, Codec2, DatacMode
from pyrsos.sim.audio import AudioChannel, AudioPath, Multipath

PUBLISHED_CHANNEL = Multipath(delay_ms=2.0, spread_hz=0.7071)
# Mode: signal-to-noise ratio in 3 kHz, packets of 100 (codec2, README_data.md).
PUBLISHED = {DatacMode.DATAC4: (-4.0, 90), DatacMode.DATAC3: (0.0, 74), DatacMode.DATAC1: (5.0, 92)}
BURSTS = 5  # on one channel, so that many different fades are met
GAP = SAMPLE_RATE * 3 // 2
PIECE = SAMPLE_RATE  # read at a time


def received(mode: DatacMode, path: AudioPath, bursts: int, first_seed: int = 1) -> int:
    """How many of ``bursts`` bursts arrive exactly over ``path``."""
    library, count = Codec2(), 0
    for seed in range(first_seed, first_seed + (bursts + BURSTS - 1) // BURSTS):
        sent = random.Random(f"datac:{mode.name}:{seed}")
        channel = AudioChannel(seed)
        channel.set_path("SV1TEU", "QD1ABC", path)
        sender, receiver = library.modem(mode), library.modem(mode)
        at, payloads, found = GAP, [], []
        for _ in range(min(BURSTS, bursts - (seed - first_seed) * BURSTS)):
            payloads.append(sent.randbytes(mode.payload_bytes))
            audio = sender.modulate(payloads[-1])
            channel.send("SV1TEU", at, audio)
            at += len(audio) // SAMPLE_BYTES + GAP + sent.randrange(SAMPLE_RATE)
        for start in range(0, at, PIECE):
            heard = receiver.receive(channel.listen("QD1ABC", start, PIECE))
            found += [r.payload for r in heard if r.payload is not None]
        assert all(p in payloads for p in found), "a payload that was not sent"
        count += len(set(found))
        sender.close()
        receiver.close()
    return count


if __name__ == "__main__":
    N = int(sys.argv[1]) if len(sys.argv) > 1 else 100
    for mode, (snr, published) in PUBLISHED.items():
        for label, multipath in (("noise only", None), ("published channel", PUBLISHED_CHANNEL)):
            row = {
                db: f"{100 * received(mode, AudioPath(db, multipath), N) / N:.1f}"
                for db in (snr - 3, snr, snr + 3)
            }
            print(f"{mode.name} {label}: percent by dB {row}; published {published} at {snr}")
