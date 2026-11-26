# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pyrsos-SIM receiver-driven rate control (spec Appendix A.5; T4.9).

Each direction of a link starts in mode 0 and the receiver of that
direction decides its rate. The receiver asks for one mode up after 8
consecutive data bursts in the current mode decoded with an SNR that meets
the next mode's target, and at least 3 bursts after the last change; one
mode down after 2 consecutive undecodable data bursts or an SNR 3 dB below
the current mode's target. RATE_REQUEST is answered with RATE_ACCEPT, the
sender's next data burst goes in the new mode, and the receiver confirms
with RATE_CONFIRM once it decoded that burst. Without the confirmation
after 2 data bursts in the new mode, or without an accept after 3 requests,
both keep the last mode they both confirmed. Rate bursts always go in mode
0, so the robust mode stays usable throughout (invariant 10).

One controller serves one link, the two stations of a Pyrsos-SIM session:
rate bursts carry no addresses (A.3). Several links per station are for
the multi-station work of M6.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pyrsos.adapters.sim.burst import BurstType, RateBurst

TARGET_DB = {0: float("-inf"), 1: 3.0, 2: 9.0}  # A.5 simulation targets
FASTEST = max(TARGET_DB)
UPSHIFT_AFTER = 8  # consecutive good data bursts
SETTLE_BURSTS = 3  # bursts since the last change before an upshift
DOWNSHIFT_AFTER = 2  # consecutive undecodable data bursts
DOWNSHIFT_MARGIN_DB = 3.0
CONFIRM_WITHIN = 2  # data bursts in the new mode without RATE_CONFIRM
REQUEST_TRIES = 3


def decodable(mode: int, snr_db: float) -> bool:
    """A burst in ``mode`` decodes only at or above the mode's SNR target."""
    return snr_db >= TARGET_DB[mode]


@dataclass
class RateControl:
    # ---- as the sender of data in this direction
    tx_confirmed: int = 0
    tx_pending: int | None = None  # accepted, not yet confirmed
    tx_pending_tid: int | None = None
    tx_in_pending: int = 0  # data bursts sent in the pending mode
    last_answer: RateBurst | None = None  # cached RATE_ACCEPT for a duplicate request
    # ---- as the receiver deciding the other direction
    rx_confirmed: int = 0
    rx_confirm: RateBurst | None = None  # the last RATE_CONFIRM, repeated while settling
    rx_request: tuple[int, int] | None = None  # (transaction, mode) asked for
    rx_accepted: bool = False
    rx_tries: int = 0
    rx_good: int = 0
    rx_bad: int = 0
    rx_since_change: int = SETTLE_BURSTS
    next_tid: int = 1
    log: list[str] = field(default_factory=list)

    # ================================================== sender of data

    def data_mode(self) -> int:
        """The mode for the next data burst: the pending one while it may still be
        confirmed, else the last confirmed one (A.5 fallback)."""
        if self.tx_pending is not None and self.tx_in_pending >= CONFIRM_WITHIN:
            self.log.append(
                f"no confirmation of mode {self.tx_pending}: back to {self.tx_confirmed}"
            )
            self.tx_pending, self.tx_pending_tid = None, None
        return self.tx_confirmed if self.tx_pending is None else self.tx_pending

    def data_sent(self, mode: int) -> None:
        if self.tx_pending is not None and mode == self.tx_pending:
            self.tx_in_pending += 1

    def on_request(self, burst: RateBurst) -> RateBurst:
        """RATE_REQUEST from the receiver: accept it. A duplicate gets the cached
        answer and moves nothing (A.5)."""
        if self.last_answer is not None and self.last_answer.transaction == burst.transaction:
            return self.last_answer
        self.tx_pending, self.tx_pending_tid, self.tx_in_pending = (
            burst.requested_mode,
            burst.transaction,
            0,
        )
        self.last_answer = RateBurst(BurstType.RATE_ACCEPT, burst.transaction, burst.requested_mode)
        return self.last_answer

    def on_confirm(self, burst: RateBurst) -> None:
        """RATE_CONFIRM for the change this sender accepted last: the new mode is
        confirmed by both, also when it arrives after a fallback (decision 0045)."""
        last = self.last_answer
        if last is None or burst.transaction != last.transaction:
            return
        if burst.requested_mode != last.requested_mode or self.tx_confirmed == burst.requested_mode:
            return
        self.tx_confirmed = burst.requested_mode
        self.tx_pending, self.tx_pending_tid = None, None
        self.log.append(f"sending in mode {self.tx_confirmed}, confirmed")

    # ======================================= receiver deciding the rate

    def data_received(self, mode: int, snr_db: float, now_ms: int = 0) -> RateBurst | None:
        """A data burst decoded in ``mode``: confirm a change, repeat that
        confirmation while the change settles, or perhaps ask for one."""
        if self.rx_request is not None and self.rx_accepted and mode == self.rx_request[1]:
            tid, new = self.rx_request
            self.rx_confirmed, self.rx_request, self.rx_accepted = new, None, False
            self.rx_good = self.rx_bad = self.rx_since_change = 0
            self.rx_confirm = RateBurst(BurstType.RATE_CONFIRM, tid, new)
            self.log.append(f"receiving in mode {new}, confirmed")
            return self.rx_confirm
        if mode != self.rx_confirmed:
            return None
        self.rx_bad = 0
        self.rx_since_change += 1
        if self.rx_confirm is not None and self.rx_since_change <= CONFIRM_WITHIN:
            # A sender sends at most 2 bursts in a mode it has not seen confirmed:
            # each one repeats the confirmation, in case it was lost (decision 0045).
            return self.rx_confirm
        self.rx_confirm = None
        current = self.rx_confirmed
        if current > 0 and snr_db < TARGET_DB[current] - DOWNSHIFT_MARGIN_DB:
            return self._ask(current - 1)
        if current < FASTEST and snr_db >= TARGET_DB[current + 1]:
            self.rx_good += 1
        else:
            self.rx_good = 0
        if self.rx_good >= UPSHIFT_AFTER and self.rx_since_change >= SETTLE_BURSTS:
            return self._ask(current + 1)
        return None

    def undecodable(self) -> RateBurst | None:
        """A data burst arrived but did not decode."""
        self.rx_good = 0
        self.rx_bad += 1
        if self.rx_bad >= DOWNSHIFT_AFTER and self.rx_confirmed > 0:
            return self._ask(self.rx_confirmed - 1)
        return None

    def on_accept(self, burst: RateBurst) -> None:
        if self.rx_request is not None and burst.transaction == self.rx_request[0]:
            self.rx_accepted = True

    def request_due(self) -> RateBurst | None:
        """The wait for RATE_ACCEPT or the first burst passed: ask again, or after
        3 tries keep the last confirmed mode (A.5)."""
        if self.rx_request is None:
            return None
        if self.rx_tries >= REQUEST_TRIES or self.rx_accepted:
            self.log.append(
                f"mode {self.rx_request[1]} not reached: staying in {self.rx_confirmed}"
            )
            self.rx_request, self.rx_accepted, self.rx_good = None, False, 0
            return None
        self.rx_tries += 1
        tid, mode = self.rx_request
        return RateBurst(BurstType.RATE_REQUEST, tid, mode)

    def _ask(self, mode: int) -> RateBurst | None:
        if self.rx_request is not None:
            return None  # one change at a time
        tid, self.next_tid = self.next_tid, (self.next_tid % 255) + 1
        self.rx_request, self.rx_accepted, self.rx_tries = (tid, mode), False, 1
        self.rx_good = self.rx_bad = 0
        return RateBurst(BurstType.RATE_REQUEST, tid, mode)

    def reset(self) -> None:
        """Link loss or recovery: both directions back to mode 0 at once (A.5)."""
        self.tx_confirmed, self.tx_pending, self.tx_pending_tid = 0, None, None
        self.rx_confirmed, self.rx_request, self.rx_accepted = 0, None, False
        self.rx_confirm = None
        self.rx_good = self.rx_bad = 0
