# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pyrsos-SIM receiver-driven rate control: spec Appendix A.5 (T4.9)."""

from pyrsos.adapters.sim.burst import BurstType, RateBurst
from pyrsos.adapters.sim.rate import RateControl, decodable

REQ, ACC, CONF = BurstType.RATE_REQUEST, BurstType.RATE_ACCEPT, BurstType.RATE_CONFIRM


def good_bursts(rx: RateControl, n: int, mode: int, snr: float) -> RateBurst | None:
    out = None
    for _ in range(n):
        out = rx.data_received(mode, snr) or out
    return out


def test_decodable_by_mode_target() -> None:
    assert decodable(0, -20.0) and decodable(1, 3.0) and not decodable(1, 2.9)
    assert decodable(2, 9.0) and not decodable(2, 8.9)


def test_upshift_after_eight_good_bursts_and_the_full_exchange() -> None:
    rx, tx = RateControl(), RateControl()  # B receives, A sends
    assert good_bursts(rx, 7, 0, 5.0) is None
    request = rx.data_received(0, 5.0)
    assert request == RateBurst(REQ, 1, 1)
    accept = tx.on_request(request)
    assert accept == RateBurst(ACC, 1, 1) and tx.on_request(request) is accept  # duplicate: cached
    rx.on_accept(accept)
    assert tx.data_mode() == 1  # the next data burst goes in the new mode
    tx.data_sent(1)
    confirm = rx.data_received(1, 5.0)
    assert confirm == RateBurst(CONF, 1, 1) and rx.rx_confirmed == 1
    tx.on_confirm(confirm)
    assert tx.tx_confirmed == 1 and tx.tx_pending is None


def test_no_upshift_below_the_next_target_or_too_soon() -> None:
    rx = RateControl()
    assert good_bursts(rx, 20, 0, 2.0) is None  # 2 dB: mode 1 needs 3
    rx = RateControl(rx_confirmed=1, rx_since_change=0)
    assert good_bursts(rx, 2, 1, 12.0) is None  # fewer than 3 bursts since the change
    assert good_bursts(rx, 6, 1, 12.0) == RateBurst(REQ, 1, 2)


def test_downshift_on_low_snr_or_two_undecodable_bursts() -> None:
    rx = RateControl(rx_confirmed=2)
    assert rx.data_received(2, 5.9) == RateBurst(REQ, 1, 1)  # 3 dB below 9
    rx = RateControl(rx_confirmed=1)
    assert rx.undecodable() is None
    assert rx.undecodable() == RateBurst(REQ, 1, 0)
    assert RateControl().undecodable() is None and RateControl().undecodable() is None  # at 0


def test_without_confirmation_the_sender_falls_back() -> None:
    tx = RateControl()
    tx.on_request(RateBurst(REQ, 4, 1))
    for _ in range(2):  # two data bursts in the new mode, no RATE_CONFIRM
        assert tx.data_mode() == 1
        tx.data_sent(1)
    assert tx.data_mode() == 0 and tx.tx_pending is None
    tx.on_confirm(RateBurst(CONF, 9, 1))  # for another transaction: changes nothing
    assert tx.tx_confirmed == 0
    tx.data_sent(0)


def test_a_request_without_accept_is_tried_three_times() -> None:
    rx = RateControl()
    request = good_bursts(rx, 8, 0, 5.0)
    assert request == RateBurst(REQ, 1, 1)
    assert rx.request_due() == request and rx.request_due() == request  # tries 2 and 3
    assert rx.request_due() is None and rx.rx_request is None  # stays in mode 0
    assert rx.request_due() is None
    assert rx.data_received(0, 5.0) is None  # counting starts again


def test_accepted_but_first_burst_never_decoded_gives_up() -> None:
    rx = RateControl()
    request = good_bursts(rx, 8, 0, 5.0)
    assert request is not None
    rx.on_accept(RateBurst(ACC, request.transaction, 1))
    rx.on_accept(RateBurst(ACC, 99, 1))  # another transaction: ignored
    assert rx.request_due() is None and rx.rx_confirmed == 0
    assert good_bursts(rx, 1, 1, 5.0) is None  # a burst in another mode is not counted


def test_a_lost_confirm_is_repeated_and_a_late_one_still_counts() -> None:
    rx, tx = RateControl(), RateControl()
    request = good_bursts(rx, 8, 0, 5.0)
    assert request is not None
    rx.on_accept(tx.on_request(request))
    tx.data_sent(tx.data_mode())
    first = rx.data_received(1, 5.0)  # RATE_CONFIRM, lost on the way
    tx.data_sent(tx.data_mode())
    again = rx.data_received(1, 5.0)  # the second burst repeats it (decision 0045)
    assert first == again == RateBurst(CONF, request.transaction, 1)
    assert tx.data_mode() == 0  # both copies lost: the sender falls back
    tx.on_confirm(again)  # a copy arrives late: the change both made stands
    assert tx.tx_confirmed == 1 and tx.data_mode() == 1
    tx.on_confirm(again)  # once is enough
    tx.on_confirm(RateBurst(CONF, 77, 1))  # another transaction: ignored
    assert tx.tx_confirmed == 1
    assert rx.data_received(1, 5.0) == again  # a third burst: still settling
    assert rx.data_received(1, 5.0) is None and rx.rx_confirm is None  # settled


def test_one_change_at_a_time_and_reset() -> None:
    rx = RateControl()
    good_bursts(rx, 8, 0, 5.0)
    assert rx._ask(0) is None  # a request is already open
    rx.reset()
    assert (rx.rx_confirmed, rx.rx_request, rx.tx_confirmed) == (0, None, 0)
    ids = [RateControl(next_tid=255)._ask(1)]
    assert ids[0] is not None and ids[0].transaction == 255
