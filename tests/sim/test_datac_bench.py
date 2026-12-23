# SPDX-License-Identifier: AGPL-3.0-or-later
"""The DATAC modes over the audio channel (T7.2; decision 0111): PYRSOS_BENCH_BURSTS
bursts for each figure, 30 in CI, 1,000 at night."""

import math
import os
import random

import pytest

from pyrsos.adapters.datac.codec2 import Codec2, DatacMode
from pyrsos.sim.audio import AudioChannel, AudioPath
from tests.codec2 import needs_codec2
from tests.datac_bench import PUBLISHED, PUBLISHED_CHANNEL, received

pytestmark = needs_codec2
BURSTS = int(os.environ.get("PYRSOS_BENCH_BURSTS", "30"))
# Measured over 1,000 bursts at the published signal-to-noise ratios (0111).
MEASURED = {DatacMode.DATAC4: 0.825, DatacMode.DATAC3: 0.731, DatacMode.DATAC1: 0.825}


@pytest.mark.parametrize("mode", DatacMode)
def test_the_published_channel_gives_the_measured_share(mode: DatacMode) -> None:
    share = MEASURED[mode]
    got = received(mode, AudioPath(PUBLISHED[mode][0], PUBLISHED_CHANNEL), BURSTS) / BURSTS
    # Four standard errors, and a quarter more: bursts on one channel share fades.
    assert got == pytest.approx(share, abs=5 * math.sqrt(share * (1 - share) / BURSTS))


@pytest.mark.parametrize("mode", DatacMode)
def test_every_burst_arrives_without_fading_and_none_far_below_the_noise(mode: DatacMode) -> None:
    assert received(mode, AudioPath(10.0), 10) == 10
    assert received(mode, AudioPath(-15.0), 5) == 0


@pytest.mark.parametrize("mode", DatacMode)
def test_a_receiver_accepts_an_offset_of_40_hz_and_not_of_80(mode: DatacMode) -> None:
    assert received(mode, AudioPath(10.0, offset_hz=40.0), 5) == 5
    assert received(mode, AudioPath(10.0, offset_hz=80.0), 5) == 0


def test_of_two_bursts_that_overlap_only_the_stronger_one_arrives() -> None:
    library, mode = Codec2(), DatacMode.DATAC3
    for seed in range(5):
        draw = random.Random(seed)
        channel = AudioChannel(seed)
        channel.set_path("SV1TEU", "QD1ABC", AudioPath(20.0))
        channel.set_path("QK1A", "QD1ABC", AudioPath(10.0))
        strong, weak = (draw.randbytes(mode.payload_bytes) for _ in range(2))
        sender = library.modem(mode)
        channel.send("SV1TEU", 12_000, sender.modulate(strong))
        channel.send("QK1A", 12_000 + draw.randrange(2_000, 20_000), sender.modulate(weak))
        found = library.modem(mode).receive(channel.listen("QD1ABC", 0, 90_000))
        assert [r.payload for r in found] == [strong]
