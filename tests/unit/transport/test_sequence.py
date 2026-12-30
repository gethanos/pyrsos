# SPDX-License-Identifier: AGPL-3.0-or-later
"""The numbers of discovery frames over a restart (spec 4.4; decision 0161)."""

import random

from pyrsos.transport.antireplay import DiscoveryReplay, Verdict
from pyrsos.transport.halves import StoreUnavailable
from pyrsos.transport.sequence import BLOCK, SEQUENCE_SPACE, SKIPPED, DiscoverySequence


class Kept:
    def __init__(self, sequence: int | None = None) -> None:
        self.sequence, self.fails, self.writes = sequence, False, 0

    def discovery_sequence(self) -> int | None:
        if self.fails:
            raise StoreUnavailable("disk")
        return self.sequence

    def keep_discovery_sequence(self, sequence: int) -> None:
        if self.fails:
            raise StoreUnavailable("disk")
        self.sequence, self.writes = sequence, self.writes + 1


def test_a_restart_goes_on_with_a_newer_number_whenever_the_program_ended() -> None:
    kept, replay = Kept(SEQUENCE_SPACE - 100), DiscoveryReplay(64)  # over the end of the space
    for run in range(60):
        sequence = DiscoverySequence(random.Random(run), kept)
        assert sequence.goes_on
        for _ in range(run % 7 * 25):  # and then it is killed
            assert replay.check("SV1TEU", sequence.take(), run) is Verdict.ACCEPT


def test_a_hundred_starts_that_nobody_heard_are_still_newer() -> None:
    kept, replay = Kept(5), DiscoveryReplay(64)
    sequence = DiscoverySequence(random.Random(1), kept)
    assert replay.check("SV1TEU", sequence.take(), 0) is Verdict.ACCEPT
    for run in range(100):  # within the two minutes that a receiver remembers
        sequence = DiscoverySequence(random.Random(run), kept)
    assert replay.check("SV1TEU", sequence.take(), 119_000) is Verdict.ACCEPT


def test_the_store_is_written_once_for_a_block() -> None:
    kept = Kept()
    sequence = DiscoverySequence(random.Random(1), kept)
    first = sequence.take()
    assert [sequence.take() for _ in range(BLOCK * 3)] == [
        (first + n) % SEQUENCE_SPACE for n in range(1, BLOCK * 3 + 1)
    ]
    assert kept.writes == 4


def test_without_its_last_number_a_station_does_not_go_on() -> None:
    assert not DiscoverySequence(random.Random(1)).goes_on
    kept = Kept(5)
    kept.fails = True
    assert not DiscoverySequence(random.Random(1), kept).goes_on


def test_a_store_that_fails_later_does_not_keep_a_frame_back() -> None:
    kept = Kept(5)
    sequence = DiscoverySequence(random.Random(1), kept)
    kept.fails, first = True, 5 + SKIPPED
    assert [sequence.take() for _ in range(BLOCK + 3)] == list(range(first, first + BLOCK + 3))
    kept.fails = False
    sequence.take()  # told again as soon as the store works
    assert kept.sequence == first + BLOCK + 3 + BLOCK


def test_a_restart_goes_beyond_what_was_sent_while_the_store_failed() -> None:
    kept, replay = Kept(5), DiscoveryReplay(64)
    sequence = DiscoverySequence(random.Random(1), kept)
    kept.fails = True
    for _ in range(BLOCK + SKIPPED):
        assert replay.check("SV1TEU", sequence.take(), 0) is Verdict.ACCEPT
    kept.fails = False  # the store works again, and the program ends before its next frame
    again = DiscoverySequence(random.Random(2), kept)
    assert again.goes_on and replay.check("SV1TEU", again.take(), 1) is Verdict.ACCEPT
