# SPDX-License-Identifier: AGPL-3.0-or-later
"""A mode's receiver and its spare (decision 0114)."""

import random
from dataclasses import dataclass, field
from typing import cast

import pytest

pytest.importorskip("numpy")

from pyrsos.adapters.datac.codec2 import Codec2, DatacMode, DatacModem, Received
from pyrsos.adapters.datac.receiver import KEEP_SPARE, ModeReceiver
from pyrsos.sim.audio import AudioChannel, AudioPath, Multipath
from tests.codec2 import needs_codec2

PIECE = 400
POOR = Multipath(delay_ms=2.0, spread_hz=0.7071)

# ------------------------------------------------------- with scripted receivers

BURST = 1_000  # samples


@dataclass
class ScriptedModem:
    burst_samples: int = BURST
    in_burst: bool = False
    closed: bool = False
    results: list[Received] = field(default_factory=list)

    def receive(self, audio: bytes) -> list[Received]:
        results, self.results = self.results, []
        return results

    def close(self) -> None:
        self.closed = True


class ScriptedLibrary:
    def __init__(self) -> None:
        self.opened: list[ScriptedModem] = []

    def modem(self, mode: DatacMode) -> DatacModem:
        self.opened.append(ScriptedModem())
        return cast(DatacModem, self.opened[-1])

    def open(self) -> int:
        return sum(not m.closed for m in self.opened)


def scripted() -> tuple[ScriptedLibrary, ModeReceiver]:
    library = ScriptedLibrary()
    return library, ModeReceiver(cast(Codec2, library), DatacMode.DATAC3)


def hear(receiver: ModeReceiver, samples: int) -> list[Received]:
    return receiver.receive(bytes(2 * samples))


def test_the_spare_runs_only_while_it_can_help_and_there_is_only_one() -> None:
    library, receiver = scripted()
    hear(receiver, 500)
    assert receiver.running == 1
    first = library.opened[0]
    first.in_burst = True
    for _ in range(5):
        hear(receiver, 500)
        assert receiver.running == library.open() == 2 == len(library.opened)
    first.in_burst, library.opened[1].in_burst = False, True  # the later burst goes on
    hear(receiver, 500)
    assert receiver.running == 2 and receiver.in_burst
    library.opened[1].in_burst = False
    hear(receiver, KEEP_SPARE - 1)
    assert receiver.running == 2
    hear(receiver, 1)
    assert receiver.running == library.open() == 1
    assert not first.closed  # the first is never the one that goes


def test_closing_in_the_middle_of_a_burst_closes_both() -> None:
    library, receiver = scripted()
    library.opened[0].in_burst = True
    hear(receiver, 500)
    assert library.open() == 2
    receiver.close()
    assert library.open() == 0 == receiver.running


def test_results_are_timed_from_the_first_sample_whichever_receiver_has_them() -> None:
    library, receiver = scripted()
    library.opened[0].in_burst = True
    hear(receiver, 5_000)
    library.opened[1].results = [Received(b"late", 700, 1.0)]
    assert [b.end_sample for b in hear(receiver, 1_000)] == [5_700]


def test_one_burst_received_twice_is_reported_once() -> None:
    library, receiver = scripted()
    library.opened[0].in_burst = True
    hear(receiver, 5_000)
    first, spare = library.opened
    # In the same piece of sound, or one after the other.
    first.results, spare.results = [Received(b"a", 5_400, 1.0)], [Received(b"a", 450, 1.0)]
    assert [b.payload for b in hear(receiver, 500)] == [b"a"]
    spare.results = [Received(b"a", 520, 1.0)]
    assert hear(receiver, 500) == []
    # The spare failing at a burst the first has received is no failure.
    spare.results = [Received(None, 530, 1.0)]
    assert hear(receiver, 10) == []
    # The same bytes in a later burst are another burst: a frame sent again.
    first.results = [Received(b"a", 5_400 + BURST, 1.0)]
    assert [b.payload for b in hear(receiver, 500)] == [b"a"]


def test_a_repeat_is_known_with_another_burst_in_between() -> None:
    library, receiver = scripted()
    library.opened[0].in_burst = True
    hear(receiver, 5_000)
    first, spare = library.opened
    found = []
    first.results = [Received(b"a", 5_100, 1.0)]
    found += hear(receiver, 200)
    spare.results = [Received(b"b", 250, 1.0)]
    found += hear(receiver, 200)
    spare.results = [Received(b"a", 420, 1.0)]
    found += hear(receiver, 200)
    assert [b.payload for b in found] == [b"a", b"b"]


def test_different_bursts_are_both_reported() -> None:
    library, receiver = scripted()
    library.opened[0].in_burst = True
    hear(receiver, 5_000)
    first, spare = library.opened
    first.results, spare.results = [Received(b"a", 5_100, 1.0)], [Received(b"b", 300, 1.0)]
    assert [b.payload for b in hear(receiver, 500)] == [b"a", b"b"]
    # The first loses its burst, and the spare has the later one.
    first.results = [Received(None, 7_000, 1.0)]
    assert [b.payload for b in hear(receiver, 2_000)] == [None]
    spare.results = [Received(b"c", 2_600, 1.0)]
    assert [b.payload for b in hear(receiver, 1_000)] == [b"c"]


# ---------------------------------------------------------- with the real modem


def collision(mode: DatacMode, after_s: float, seed: int) -> tuple[bool, bool, int]:
    """A burst at 5 dB, and one of 15 dB that starts ``after_s`` later: whether one
    receiver alone gets the later one, whether one with its spare does, and how
    many receivers are left open at the end."""
    library, channel = Codec2(), AudioChannel(seed)
    channel.set_path("weak", "here", AudioPath(5.0))
    channel.set_path("strong", "here", AudioPath(15.0))
    sender, alone, receiver = library.modem(mode), library.modem(mode), ModeReceiver(library, mode)
    draw = random.Random(seed)
    weak, strong = (draw.randbytes(mode.payload_bytes) for _ in range(2))
    later = 8_000 + int(after_s * 8_000)
    channel.send("weak", 8_000, sender.modulate(weak))
    channel.send("strong", later, sender.modulate(strong))
    by_one, by_two = [], []
    for at in range(0, later + sender.burst_samples + 2 * KEEP_SPARE, PIECE):
        sound = channel.listen("here", at, PIECE)
        by_one += [b.payload for b in alone.receive(sound)]
        by_two += [b.payload for b in receiver.receive(sound)]
    assert by_two.count(strong) <= 1
    return strong in by_one, strong in by_two, receiver.running


@needs_codec2
@pytest.mark.parametrize("after_s", [0.4, 2.0])
@pytest.mark.parametrize("mode", [DatacMode.DATAC3, DatacMode.DATAC1])
def test_a_stronger_burst_that_starts_later_is_received(mode: DatacMode, after_s: float) -> None:
    for seed in range(3):
        assert collision(mode, after_s, seed) == (False, True, 1)


@needs_codec2
@pytest.mark.parametrize("mode,snr_db", [(DatacMode.DATAC3, 0.0), (DatacMode.DATAC1, 5.0)])
def test_without_collisions_nothing_is_lost_or_repeated(mode: DatacMode, snr_db: float) -> None:
    # In fading, near the limit, where a difference would show.
    library, total = Codec2(), 0
    for seed in range(6):
        channel, draw = AudioChannel(seed), random.Random(seed)
        channel.set_path("A", "B", AudioPath(snr_db, POOR))
        sender, alone = library.modem(mode), library.modem(mode)
        receiver, at = ModeReceiver(library, mode), 8_000
        for _ in range(4):
            channel.send("A", at, sender.modulate(draw.randbytes(mode.payload_bytes)))
            at += sender.burst_samples + draw.randrange(1_000, 12_000)
        one: list[bytes | None] = []
        two: list[bytes | None] = []
        for start in range(0, at + 8_000, PIECE):
            sound = channel.listen("B", start, PIECE)
            one += [b.payload for b in alone.receive(sound)]
            two += [b.payload for b in receiver.receive(sound)]
        got = [p for p in two if p is not None]
        assert {p for p in one if p is not None} <= set(got)
        assert len(got) == len(set(got))
        total += len(got)
    assert total >= 12
