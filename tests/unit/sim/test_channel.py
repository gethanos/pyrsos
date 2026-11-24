# SPDX-License-Identifier: AGPL-3.0-or-later
"""Channel models: statistics within tolerance, determinism, half-duplex (T2.4).

Every test uses a fixed seed, so results never change between runs; the
tolerances say how far a correct model may stray from its expectation and
are set from the sampling error of each measurement.
"""

import math

import pytest

from pyrsos.sim.channel import Channel, Delivery, GilbertElliott, PathModel

B = b"\x00\x00\x01\x00\x01x"


def channel(model: PathModel, seed: int = 1, stations: tuple[str, ...] = ("A", "B")) -> Channel:
    ch = Channel(seed, default=model)
    for s in stations:
        ch.attach(s)
    return ch


def send_many(ch: Channel, n: int, spacing_ms: int = 1000, src: str = "A") -> list[list[Delivery]]:
    """n bursts of 100 ms, one every spacing_ms; the deliveries of each."""
    return [ch.transmit(src, B, i * spacing_ms, i * spacing_ms + 100) for i in range(n)]


def within_binomial(count: int, n: int, p: float, sigmas: float = 5.0) -> bool:
    return abs(count - n * p) <= sigmas * math.sqrt(n * p * (1 - p))


def test_perfect_channel_delivers_every_burst_unchanged() -> None:
    ch = channel(PathModel())
    for i, ds in enumerate(send_many(ch, 100)):
        assert ds == [Delivery("A", "B", B, i * 1000, i * 1000 + 100, i * 1000)]


@pytest.mark.parametrize("p", [0.01, 0.2, 0.5, 0.9])
def test_independent_loss_rate(p: float) -> None:
    n = 40_000
    lost = sum(1 for ds in send_many(channel(PathModel(loss=p)), n) if not ds)
    assert within_binomial(lost, n, p)


def test_independent_loss_has_no_memory() -> None:
    # After a loss, the next burst is lost with the same probability.
    outcomes = [not ds for ds in send_many(channel(PathModel(loss=0.3)), 40_000)]
    after_loss = [b for a, b in zip(outcomes, outcomes[1:], strict=False) if a]
    assert within_binomial(sum(after_loss), len(after_loss), 0.3)


def test_gilbert_elliott_loss_share_and_fade_length() -> None:
    # 20 s good, 5 s bad on average; bursts every second.
    ge = GilbertElliott(mean_good_ms=20_000, mean_bad_ms=5_000)
    assert ge.fraction_bad == pytest.approx(0.2) and ge.mean_loss == pytest.approx(0.2)
    outcomes = [not ds for ds in send_many(channel(PathModel(fading=ge)), 200_000)]
    assert sum(outcomes) / len(outcomes) == pytest.approx(0.2, rel=0.05)
    runs, current = [], 0
    for lost in outcomes:
        if lost:
            current += 1
        elif current:
            runs.append(current)
            current = 0
    # Sampled every 1 s, a bad period of mean 5 s holds on average
    # 1 / (1 - exp(-1/5)) samples, given it holds one. A good gap that falls
    # between two samples (probability 1 - 20 (1 - exp(-1/20))) joins two bad
    # periods into one run.
    per_fade = 1 / (1 - math.exp(-1 / 5))
    merge = 1 - 20 * (1 - math.exp(-1 / 20))
    expected = per_fade / (1 - merge)
    assert sum(runs) / len(runs) == pytest.approx(expected, rel=0.02)
    # Losses cluster: far longer runs than independent loss at the same rate.
    assert max(runs) > 30


def test_gilbert_elliott_partial_loss_in_each_state() -> None:
    ge = GilbertElliott(mean_good_ms=3_000, mean_bad_ms=1_000, loss_good=0.05, loss_bad=0.7)
    assert ge.mean_loss == pytest.approx(0.25 * 0.7 + 0.75 * 0.05)
    outcomes = [not ds for ds in send_many(channel(PathModel(fading=ge)), 100_000, 500)]
    assert sum(outcomes) / len(outcomes) == pytest.approx(ge.mean_loss, rel=0.05)


def test_fading_and_independent_loss_combine() -> None:
    ge = GilbertElliott(mean_good_ms=4_000, mean_bad_ms=1_000)
    outcomes = [not ds for ds in send_many(channel(PathModel(loss=0.1, fading=ge)), 100_000)]
    expected = 1 - (1 - 0.2) * (1 - 0.1)
    assert sum(outcomes) / len(outcomes) == pytest.approx(expected, rel=0.05)


def test_delay_and_jitter() -> None:
    n = 20_000
    deliveries = [ds[0] for ds in send_many(channel(PathModel(delay_ms=100, jitter_ms=50)), n)]
    delays = [d.start_ms - d.sent_ms for d in deliveries]
    assert min(delays) == 100 and max(delays) == 150
    assert sum(delays) / n == pytest.approx(125, abs=5 * 50 / math.sqrt(12 * n))
    assert all(d.end_ms - d.start_ms == 100 for d in deliveries)  # duration unchanged


def test_reordering_holds_bursts_back_so_later_ones_overtake() -> None:
    n = 20_000
    model = PathModel(delay_ms=50, reorder=0.1, reorder_ms=2_500)
    deliveries = [ds[0] for ds in send_many(channel(model), n)]
    held = sum(1 for d in deliveries if d.start_ms - d.sent_ms == 2_550)
    assert within_binomial(held, n, 0.1)
    arrival_order = sorted(range(n), key=lambda i: deliveries[i].start_ms)
    assert arrival_order != list(range(n))


def test_duplication() -> None:
    n = 40_000
    model = PathModel(delay_ms=10, duplicate=0.05, duplicate_ms=300)
    results = send_many(channel(model), n)
    doubles = [ds for ds in results if len(ds) == 2]
    assert within_binomial(len(doubles), n, 0.05)
    for first, copy in doubles:
        assert not first.copy and copy.copy and copy.burst == first.burst
        assert 0 <= copy.start_ms - first.start_ms <= 300


def test_asymmetric_paths() -> None:
    ch = channel(PathModel())
    ch.set_path("A", "B", PathModel(loss=0.5))
    n = 20_000
    a_to_b = sum(1 for ds in send_many(ch, n, src="A") if ds)
    ch2 = channel(PathModel())
    ch2.set_path("A", "B", PathModel(loss=0.5))
    b_to_a = sum(1 for ds in send_many(ch2, n, src="B") if ds)
    assert within_binomial(a_to_b, n, 0.5) and b_to_a == n


def test_set_link_makes_two_independent_paths() -> None:
    ch = channel(PathModel())
    ch.set_link("A", "B", PathModel(loss=0.5))
    a = [bool(ch.transmit("A", B, t * 1000, t * 1000 + 1)) for t in range(2000)]
    b = [bool(ch.transmit("B", B, t * 1000, t * 1000 + 1)) for t in range(2000)]
    assert a != b  # same model, separate random streams


def test_broadcast_reaches_every_other_station() -> None:
    ch = channel(PathModel(), stations=("A", "B", "C"))
    assert sorted(d.dst for d in ch.transmit("B", B, 0, 10)) == ["A", "C"]


def test_same_seed_same_result_and_paths_do_not_disturb_each_other() -> None:
    model = PathModel(loss=0.3, jitter_ms=40, duplicate=0.1, duplicate_ms=20)
    one = send_many(channel(model, seed=7), 500)
    assert send_many(channel(model, seed=7), 500) == one
    assert send_many(channel(model, seed=8), 500) != one
    # A third station adds its own paths without changing A to B.
    three = channel(model, seed=7, stations=("A", "B", "C"))
    to_b = [[d for d in ds if d.dst == "B"] for ds in send_many(three, 500)]
    assert to_b == one


def test_half_duplex_deafness() -> None:
    ch = channel(PathModel(delay_ms=200))
    (d,) = ch.transmit("A", B, 0, 1000)  # arrives at B during [200, 1200]
    assert ch.heard(d)
    ch.transmit("B", B, 1100, 1500)  # B keys up before the arrival ends
    assert not ch.heard(d)
    (d2,) = ch.transmit("A", B, 2000, 2500)  # arrives [2200, 2700]
    assert ch.heard(d2)
    ch.transmit("B", B, 2700, 2800)  # touching the end still overlaps
    assert not ch.heard(d2)
    (d3,) = ch.transmit("A", B, 4000, 4100)  # arrives [4200, 4300]
    assert ch.heard(d3)


def test_forget_before_keeps_recent_transmissions() -> None:
    ch = channel(PathModel())
    ch.transmit("B", B, 0, 100)
    ch.transmit("B", B, 500, 600)
    ch.forget_before(200)
    assert not ch.heard(Delivery("A", "B", B, 550, 560, 550))
    assert ch.heard(Delivery("A", "B", B, 50, 60, 50))  # forgotten


def test_validation() -> None:
    for kw in (
        {"loss": -0.1},
        {"reorder": 1.5},
        {"duplicate": 2},
        {"delay_ms": -1},
        {"jitter_ms": -1},
    ):
        with pytest.raises(ValueError):
            PathModel(**kw)  # type: ignore[arg-type]
    for args in ((0, 1), (1, 0), (1, 1, -0.1, 1), (1, 1, 0, 1.1)):
        with pytest.raises(ValueError):
            GilbertElliott(*args)
    ch = channel(PathModel())
    with pytest.raises(ValueError, match="already attached"):
        ch.attach("A")
    with pytest.raises(ValueError, match="unknown station"):
        ch.transmit("Z", B, 0, 1)
    with pytest.raises(ValueError, match="cannot end"):
        ch.transmit("A", B, 10, 5)
    ch.transmit("A", B, 100, 200)
    with pytest.raises(ValueError, match="back in time"):
        ch.transmit("A", B, 50, 60)
    with pytest.raises(ValueError, match="already in use"):
        ch.set_path("A", "B", PathModel(loss=0.1))


def test_fading_evolves_while_nothing_is_sent() -> None:
    # Fades of 5 s on average, a burst only every 60 s: the channel moves on
    # between bursts, so the loss share is unchanged and losses almost never
    # follow each other (only when the state is bad again 60 s later).
    ge = GilbertElliott(mean_good_ms=20_000, mean_bad_ms=5_000)
    outcomes = [not ds for ds in send_many(channel(PathModel(fading=ge)), 40_000, 60_000)]
    assert within_binomial(sum(outcomes), len(outcomes), ge.mean_loss)
    after_loss = [b for a, b in zip(outcomes, outcomes[1:], strict=False) if a]
    assert within_binomial(sum(after_loss), len(after_loss), ge.mean_loss)


def test_traffic_on_other_paths_never_changes_a_path() -> None:
    model = PathModel(loss=0.3, jitter_ms=40, fading=GilbertElliott(3_000, 1_000))
    alone = send_many(channel(model, seed=9), 2_000)
    busy = channel(model, seed=9, stations=("A", "B", "C"))
    interleaved = []
    for i in range(2_000):
        busy.transmit("B", B, i * 1000 + 300, i * 1000 + 400)  # B to A and C
        busy.transmit("C", B, i * 1000 + 500, i * 1000 + 600)  # C to A and B
        a_out = busy.transmit("A", B, i * 1000, i * 1000 + 100)
        interleaved.append([d for d in a_out if d.dst == "B"])
    assert interleaved == alone
