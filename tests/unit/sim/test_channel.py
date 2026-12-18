# SPDX-License-Identifier: AGPL-3.0-or-later
"""Channel models: statistics within tolerance, determinism, half-duplex,
collisions and capture, frequencies and retuning (T2.4, T6.1, T6.2).

Every test uses a fixed seed, so results never change between runs; the
tolerances say how far a correct model may stray from its expectation and
are set from the sampling error of each measurement.
"""

import math

import pytest

from pyrsos.sim.channel import (
    DISCOVERY_HZ,
    Channel,
    Delivery,
    Fate,
    GilbertElliott,
    PathModel,
    Reception,
)

B = b"\x00\x00\x01\x00\x01x"


def channel(
    model: PathModel,
    seed: int = 1,
    stations: tuple[str, ...] = ("A", "B"),
    capture_margin_db: float = 6.0,
) -> Channel:
    ch = Channel(seed, default=model, capture_margin_db=capture_margin_db)
    for s in stations:
        ch.attach(s)
    return ch


def send_many(ch: Channel, n: int, spacing_ms: int = 1000, src: str = "A") -> list[list[Delivery]]:
    """n bursts of 100 ms, one every spacing_ms; the deliveries of each."""
    return [ch.transmit(src, B, i * spacing_ms, i * spacing_ms + 100) for i in range(n)]


def heard(ch: Channel, delivery: Delivery) -> bool:
    return ch.reception(delivery).fate is Fate.HEARD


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
    assert heard(ch, d)
    ch.transmit("B", B, 1100, 1500)  # B keys up before the arrival ends
    assert not heard(ch, d)
    (d2,) = ch.transmit("A", B, 2000, 2500)  # arrives [2200, 2700]
    assert heard(ch, d2)
    ch.transmit("B", B, 2700, 2800)  # touching the end still overlaps
    assert not heard(ch, d2)
    (d3,) = ch.transmit("A", B, 4000, 4100)  # arrives [4200, 4300]
    assert heard(ch, d3)


def test_forget_before_keeps_recent_transmissions() -> None:
    ch = channel(PathModel())
    ch.transmit("B", B, 0, 100)
    ch.transmit("B", B, 500, 600)
    ch.forget_before(200)
    assert not heard(ch, Delivery("A", "B", B, 550, 560, 550))
    assert heard(ch, Delivery("A", "B", B, 50, 60, 50))  # forgotten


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
    with pytest.raises(ValueError, match="the same send time"):
        ch.transmit("A", B, 100, 150)  # the send time names a burst on its path
    with pytest.raises(ValueError, match="capture margin"):
        Channel(1, capture_margin_db=-1)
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


# ------------------------------------------------- many stations (decision 0097)


def overlap(ch: Channel, a_snr: float, c_snr: float) -> tuple[Delivery, Delivery]:
    """A and C each send one burst that arrives at B overlapping the other."""
    ch.set_path("A", "B", PathModel(snr_db=a_snr))
    ch.set_path("C", "B", PathModel(snr_db=c_snr))
    (a,) = [d for d in ch.transmit("A", B, 0, 1000) if d.dst == "B"]
    (c,) = [d for d in ch.transmit("C", B, 500, 1500) if d.dst == "B"]
    return a, c


def test_overlapping_arrivals_of_equal_strength_are_both_lost() -> None:
    ch = channel(PathModel(), stations=("A", "B", "C"))
    a, c = overlap(ch, 10.0, 10.0)
    assert ch.reception(a) == Reception(Fate.COLLIDED, ("C",))
    assert ch.reception(c) == Reception(Fate.COLLIDED, ("A",))


@pytest.mark.parametrize(
    ("a_snr", "c_snr", "a_fate", "c_fate"),
    [
        (16.0, 10.0, Fate.HEARD, Fate.COLLIDED),  # exactly the margin: captured
        (15.9, 10.0, Fate.COLLIDED, Fate.COLLIDED),  # just short of it
        (3.0, 20.0, Fate.COLLIDED, Fate.HEARD),
    ],
)
def test_capture_needs_the_whole_margin(
    a_snr: float, c_snr: float, a_fate: Fate, c_fate: Fate
) -> None:
    ch = channel(PathModel(), stations=("A", "B", "C"))
    a, c = overlap(ch, a_snr, c_snr)
    assert (ch.reception(a).fate, ch.reception(c).fate) == (a_fate, c_fate)


def test_the_capture_margin_is_a_channel_parameter() -> None:
    ch = channel(PathModel(), stations=("A", "B", "C"), capture_margin_db=2.0)
    a, c = overlap(ch, 12.0, 10.0)
    assert ch.reception(a).fate is Fate.HEARD and ch.reception(c).fate is Fate.COLLIDED


def test_a_burst_must_beat_every_arrival_it_overlaps() -> None:
    ch = channel(PathModel(), stations=("A", "B", "C", "D"))
    ch.set_path("D", "B", PathModel(snr_db=15.0))
    a, c = overlap(ch, 20.0, 10.0)
    (d,) = [x for x in ch.transmit("D", B, 900, 1100) if x.dst == "B"]
    assert ch.reception(a) == Reception(Fate.COLLIDED, ("D",))  # beats C, not D
    assert ch.reception(d) == Reception(Fate.COLLIDED, ("A", "C"))  # 5 dB over C is short
    assert ch.reception(c) == Reception(Fate.COLLIDED, ("A", "D"))


def test_arrivals_that_only_touch_do_not_collide() -> None:
    # Interiors only (decision 0098): one arrival ending as the next starts.
    ch = channel(PathModel(), stations=("A", "B", "C"))
    (a,) = [d for d in ch.transmit("A", B, 0, 1000) if d.dst == "B"]
    (c,) = [d for d in ch.transmit("C", B, 1000, 2000) if d.dst == "B"]
    assert heard(ch, a) and heard(ch, c)


def test_a_burst_never_collides_with_its_own_copy() -> None:
    ch = channel(PathModel(duplicate=1.0, duplicate_ms=50))
    first, copy = ch.transmit("A", B, 0, 1000)
    assert copy.copy and copy.start_ms < first.end_ms
    assert heard(ch, first) and heard(ch, copy)


def test_deafness_comes_before_collisions() -> None:
    ch = channel(PathModel(), stations=("A", "B", "C"))
    a, _ = overlap(ch, 10.0, 10.0)
    ch.transmit("B", B, 200, 300)
    assert ch.reception(a) == Reception(Fate.DEAF)


def test_a_hidden_terminal_neither_arrives_nor_interferes() -> None:
    # A and C both hear B, but not each other (decision 0097 point 1).
    ch = channel(PathModel(), stations=("A", "B", "C"))
    ch.set_link("A", "C", PathModel(audible=False))
    from_a = ch.transmit("A", B, 0, 1000)
    from_c = ch.transmit("C", B, 500, 1500)
    assert [d.dst for d in from_a] == ["B"] and [d.dst for d in from_c] == ["B"]
    assert all(ch.reception(d).fate is Fate.COLLIDED for d in from_a + from_c)
    # B answers A; C cannot hear it and A hears it whole.
    (to_a,) = [d for d in ch.transmit("B", B, 3000, 3500) if d.dst == "A"]
    assert heard(ch, to_a)


def test_a_lost_burst_does_not_interfere() -> None:
    ch = channel(PathModel(), stations=("A", "B", "C"))
    ch.set_path("C", "B", PathModel(loss=1.0))
    (a,) = [d for d in ch.transmit("A", B, 0, 1000) if d.dst == "B"]
    assert [d.dst for d in ch.transmit("C", B, 500, 1500)] == ["A"]
    assert heard(ch, a)


def test_forget_before_also_drops_old_arrivals() -> None:
    ch = channel(PathModel(), stations=("A", "B", "C"))
    a, _ = overlap(ch, 10.0, 10.0)
    ch.forget_before(2000)
    assert heard(ch, a)  # nothing left to collide with


MOVING = PathModel(
    loss=0.2,
    fading=GilbertElliott(mean_good_ms=3_000, mean_bad_ms=1_000, loss_good=0.05, loss_bad=0.5),
    jitter_ms=80,
    reorder=0.2,
    reorder_ms=400,
    duplicate=0.3,
    duplicate_ms=60,
    snr_spread_db=4.0,
)


def outcomes(ch: Channel, times: range, extra: bool) -> dict[int, list[Delivery]]:
    """What A's burst at each time brings to B, with or without other traffic
    before it on the same path and from C."""
    out = {}
    for t in times:
        if extra:
            if t:
                ch.transmit("A", B, t - 1_500, t - 1_400)
            ch.transmit("C", B, t + 7, t + 50)
        out[t] = [d for d in ch.transmit("A", B, t, t + 100) if d.dst == "B"]
    return out


def test_a_bursts_fate_does_not_depend_on_other_traffic() -> None:
    # Decision 0097 point 9: fading, loss, jitter, reordering, duplication and
    # the signal-to-noise spread of a burst depend on the seed, the path and its
    # send time only, not on what else was sent.
    times = range(0, 600_000, 3_000)
    alone = outcomes(channel(MOVING, seed=5), times, extra=False)
    busy = outcomes(channel(MOVING, seed=5, stations=("A", "B", "C")), times, extra=True)
    assert busy == alone
    # The model did vary: some bursts were lost and some duplicated.
    assert any(len(ds) == 2 for ds in alone.values()) and any(not ds for ds in alone.values())


def test_fading_depends_on_time_only() -> None:
    # Fades lose every burst and good periods none, so a delivery shows the state.
    fading = PathModel(fading=GilbertElliott(mean_good_ms=2_000, mean_bad_ms=2_000))
    times = range(0, 300_000, 5_000)
    sparse = outcomes(channel(fading, seed=9), times, extra=False)
    dense = outcomes(channel(fading, seed=9, stations=("A", "B", "C")), times, extra=True)
    assert {t: bool(ds) for t, ds in dense.items()} == {t: bool(ds) for t, ds in sparse.items()}
    assert any(sparse.values()) and not all(sparse.values())


# --------------------------------------------------- frequencies (decision 0099)

F2 = 7_150_000


def test_stations_start_on_the_discovery_frequency_and_bursts_carry_the_dial() -> None:
    ch = channel(PathModel())
    assert ch.dial_at("A", 0) == ch.dial_at("B", 99_000) == DISCOVERY_HZ
    (d,) = ch.transmit("A", B, 0, 100)
    assert d.dial_hz == DISCOVERY_HZ and heard(ch, d)
    ch.tune("A", F2, 1_000, 0)
    (d2,) = ch.transmit("A", B, 2_000, 2_100)
    assert d2.dial_hz == F2


def test_a_burst_on_another_frequency_does_not_exist_for_the_receiver() -> None:
    ch = channel(PathModel())
    ch.tune("A", F2, 0, 0)
    (d,) = ch.transmit("A", B, 1_000, 1_100)
    assert ch.reception(d) == Reception(Fate.OFF_FREQUENCY)
    ch.tune("B", F2, 2_000, 0)
    (d2,) = ch.transmit("A", B, 3_000, 3_100)
    assert heard(ch, d2)


def test_nothing_is_heard_while_settling_or_across_a_retune() -> None:
    ch = channel(PathModel())
    ch.tune("B", DISCOVERY_HZ, 1_000, 500)  # same dial, but settling until 1500
    (during,) = ch.transmit("A", B, 1_200, 1_300)
    (straddling,) = ch.transmit("A", B, 1_400, 1_600)
    assert ch.reception(during).fate is Fate.OFF_FREQUENCY
    assert ch.reception(straddling).fate is Fate.OFF_FREQUENCY
    ch.tune("B", DISCOVERY_HZ, 1_700, 300)
    (after,) = ch.transmit("A", B, 2_000, 2_050)
    assert heard(ch, after)  # settled exactly at its start
    (long,) = ch.transmit("A", B, 3_000, 4_000)
    ch.tune("B", DISCOVERY_HZ, 3_500, 0)  # retuning mid-arrival loses it
    assert ch.reception(long).fate is Fate.OFF_FREQUENCY


def test_only_bursts_on_the_same_frequency_collide() -> None:
    ch = channel(PathModel(), stations=("A", "B", "C"))
    ch.tune("C", F2, 0, 0)
    ch.set_path("A", "B", PathModel(snr_db=5.0))
    ch.set_path("C", "B", PathModel(snr_db=30.0))
    (a,) = [d for d in ch.transmit("A", B, 1_000, 2_000) if d.dst == "B"]
    (c,) = [d for d in ch.transmit("C", B, 1_500, 2_500) if d.dst == "B"]
    assert heard(ch, a)  # C is far stronger, but on another frequency
    assert ch.reception(c).fate is Fate.OFF_FREQUENCY


def test_transmitting_on_another_frequency_is_not_deafness_to_this_one() -> None:
    # The receiver's own transmission is checked only for arrivals on its dial.
    ch = channel(PathModel())
    ch.tune("A", F2, 0, 0)
    (d,) = ch.transmit("A", B, 1_000, 2_000)
    ch.transmit("B", B, 1_500, 1_600)
    assert ch.reception(d) == Reception(Fate.OFF_FREQUENCY)


def test_retuning_faults_are_refused() -> None:
    ch = channel(PathModel())
    ch.tune("A", F2, 1_000, 500)
    with pytest.raises(ValueError, match="while it settles"):
        ch.transmit("A", B, 1_499, 1_600)
    ch.transmit("A", B, 2_000, 3_000)
    with pytest.raises(ValueError, match="during its own transmission"):
        ch.tune("A", DISCOVERY_HZ, 2_500, 0)
    with pytest.raises(ValueError, match="before its last retune"):
        ch.tune("A", DISCOVERY_HZ, 900, 0)
    with pytest.raises(ValueError, match="out of range"):
        ch.tune("A", 0, 4_000, 0)
    with pytest.raises(ValueError, match="out of range"):
        ch.tune("A", F2, 4_000, -1)
    with pytest.raises(ValueError, match="unknown station"):
        ch.tune("Z", F2, 4_000, 0)


def test_a_burst_the_receiver_cannot_hear_still_interferes_on_its_frequency() -> None:
    # C's burst began before B settled, so B cannot hear it, but its signal is on
    # B's frequency and destroys A's burst there (decision 0099 point 4).
    ch = channel(PathModel(), stations=("A", "B", "C"))
    ch.tune("B", DISCOVERY_HZ, 0, 1_000)
    (c,) = [d for d in ch.transmit("C", B, 800, 1_800) if d.dst == "B"]
    (a,) = [d for d in ch.transmit("A", B, 1_200, 1_400) if d.dst == "B"]
    assert ch.reception(c).fate is Fate.OFF_FREQUENCY
    assert ch.reception(a) == Reception(Fate.COLLIDED, ("C",))
