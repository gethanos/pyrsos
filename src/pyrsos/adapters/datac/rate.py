# SPDX-License-Identifier: AGPL-3.0-or-later
"""Rate control of the Pyrsos-DATAC profile (profile section 6; decision 0116).

Each direction of a session has its own mode, decided by the station that
receives it. That station has two things to say, RATE_REQUEST and RATE_CONFIRM,
and says them in the robust blocks it sends the peer anyway, so a change of mode
costs no burst. The sender answers with its next data block, in the new mode.

It knows the two modes of the ladder. A short robust burst counts as the robust mode
here, whichever it was (decision 0136).

One ``RateControl`` serves every session of a station. It knows no frames and no
time: the adapter tells it what was sent and received.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from pyrsos.adapters.datac.block import RateCode, RateItem
from pyrsos.adapters.datac.profile import LADDER, ROBUST_MODE
from pyrsos.recent import LINES, Recent

FAST_MODE = 1

# Provisional values of the profile (section 6). Ratios are the modem's estimate.
UP_DB = 2.5  # the average of the last robust data blocks, to ask for the fast mode
AVERAGED = 4  # of them: in fading one estimate says little
DOWN_AFTER = 2  # fast blocks in a row that failed, to ask for the robust mode
FIRST_HURDLE = 4  # robust data blocks since the last change before asking
LAST_HURDLE = 16
PROVEN_AFTER = 8  # fast blocks in a row that bring the hurdle back to the first
TRIES = 3  # of a request
CONFIRMS = 3  # blocks that carry a confirmation
MOST_SESSIONS = 64  # remembered: far more than a station has open
UNANSWERED = 3  # fast blocks without an answer before the sender goes back


@dataclass(slots=True)
class _Sending:
    """This station's data to the peer."""

    mode: int = ROBUST_MODE
    confirmed: bool = True
    unanswered: int = 0
    transaction: int | None = None  # of the last request obeyed


@dataclass(slots=True)
class _Receiving:
    """The peer's data to this station, whose mode this station decides."""

    mode: int = ROBUST_MODE
    robust: int = 0  # robust data blocks since the last change
    hurdle: int = FIRST_HURDLE
    fast: int = 0  # fast blocks received since the last one that failed
    bad: int = 0  # fast blocks that failed since the last one received
    ratios: deque[float] = field(default_factory=lambda: deque(maxlen=AVERAGED))
    transaction: int = 0  # of the last request made
    asked: int | None = None  # the mode asked for, until it is seen or given up
    tries: int = 0
    confirms: int = 0  # how many more blocks carry the confirmation


@dataclass(slots=True)
class _Link:
    sending: _Sending = field(default_factory=_Sending)
    receiving: _Receiving = field(default_factory=_Receiving)


class RateControl:
    def __init__(self) -> None:
        self._links: dict[int, _Link] = {}
        self._permitted = frozenset(LADDER)
        self.log: list[tuple[int, str]] = Recent(LINES)  # (Session ID, what changed)

    def _link(self, session_id: int) -> _Link:
        link = self._links.pop(session_id, None) or _Link()
        self._links[session_id] = link  # the last used is the last to go
        if len(self._links) > MOST_SESSIONS:
            del self._links[next(iter(self._links))]
        return link

    def permit(self, modes: frozenset[int]) -> None:
        """The modes the channel profile in use permits. Every session leaves the
        others at once, and starts again from the robust mode."""
        self._permitted = (modes | {ROBUST_MODE}) & set(LADDER)
        for session_id, link in self._links.items():
            if link.sending.mode not in self._permitted or link.receiving.asked is not None:
                self.restart(session_id)

    def restart(self, session_id: int) -> None:
        """After link loss or recovery both directions start from the robust mode. The
        transaction IDs go on, so that an old request stays old."""
        link = self._links.get(session_id)
        if link is None:
            return
        link.sending = _Sending(transaction=link.sending.transaction)
        link.receiving = _Receiving(transaction=link.receiving.transaction)

    # ---------------------------------------------------------------- sending

    def mode(self, session_id: int) -> int:
        """The mode for the next data block. After ``UNANSWERED`` fast blocks without
        an answer it is the robust one: the peer's request to go back may be what
        does not get through."""
        link = self._links.get(session_id)
        if link is None:
            return ROBUST_MODE
        s = link.sending
        if s.mode != ROBUST_MODE and s.unanswered >= UNANSWERED:
            s.mode, s.confirmed, s.unanswered = ROBUST_MODE, True, 0
            self.log.append((session_id, "sending: no answer, back to the robust mode"))
        return s.mode

    def sent(self, session_id: int, mode: int, polls: bool) -> None:
        """A data block went on the air. Until the fast mode is confirmed each one
        counts as unanswered; after that, only one that asked for an answer."""
        s = self._link(session_id).sending
        if mode != ROBUST_MODE and mode == s.mode and (polls or not s.confirmed):
            s.unanswered += 1

    def item(self, item: RateItem) -> None:
        """A rate item of the peer, for this station's data."""
        s = self._link(item.session_id).sending
        if item.code is RateCode.CONFIRM:
            if not s.confirmed and item.transaction == s.transaction:
                s.confirmed, s.unanswered = True, 0
                self.log.append((item.session_id, f"sending: mode {s.mode} confirmed"))
            return
        if s.transaction is not None and not 0 < (item.transaction - s.transaction) % 256 < 128:
            return  # a repeat, or older than the last: it moves nothing
        if item.requested_mode not in self._permitted:
            return
        s.transaction = item.transaction
        if item.requested_mode != s.mode:
            s.mode, s.unanswered = item.requested_mode, 0
            s.confirmed = s.mode == ROBUST_MODE  # which needs no proof
            self.log.append((item.session_id, f"sending: mode {s.mode} from now on"))

    # -------------------------------------------------------------- receiving

    def heard(self, session_id: int) -> None:
        """Any block of the peer: it answers what this station had sent."""
        s = self._link(session_id).sending
        if s.confirmed:
            s.unanswered = 0

    def data(self, session_id: int, mode: int, snr_db: float) -> None:
        """A block with data of the peer arrived."""
        r = self._link(session_id).receiving
        if mode == ROBUST_MODE:
            self._robust_data(session_id, r, snr_db)
        else:
            self._fast_data(session_id, r)

    def _robust_data(self, session_id: int, r: _Receiving, snr_db: float) -> None:
        if r.asked == ROBUST_MODE or r.bad:
            # The peer went back, on request or by itself, because of the channel:
            # it takes longer to go up again each time.
            r.mode, r.asked, r.robust = ROBUST_MODE, None, 0
            r.hurdle, r.fast, r.bad = min(2 * r.hurdle, LAST_HURDLE), 0, 0
            self.log.append((session_id, f"receiving: robust again, hurdle {r.hurdle}"))
        r.confirms = 0
        r.robust += 1
        r.ratios.append(snr_db)
        if r.robust < r.hurdle or r.asked is not None or FAST_MODE not in self._permitted:
            return
        if sum(r.ratios) >= UP_DB * len(r.ratios):
            self._ask(r, FAST_MODE)

    def _fast_data(self, session_id: int, r: _Receiving) -> None:
        r.robust = r.bad = 0
        r.fast += 1
        # What was asked for is confirmed even if this station had not noticed that
        # the peer had gone back in between: the peer waits for it.
        if r.mode != FAST_MODE or r.asked == FAST_MODE:
            r.mode, r.asked, r.confirms = FAST_MODE, None, CONFIRMS
            self.log.append((session_id, "receiving: fast"))
        if r.fast >= PROVEN_AFTER:
            r.hurdle = FIRST_HURDLE

    def failed(self, mode: int, collided: bool) -> None:
        """A burst did not decode. Nobody can tell whose it was, so it counts for every
        session that receives in this mode. One lost in a collision says nothing
        about the channel and does not count. The estimates of the blocks that do
        arrive are no help here: in fading they look good while most are lost."""
        if mode == ROBUST_MODE or collided:
            return
        for link in self._links.values():
            r = link.receiving
            if mode in (r.mode, r.asked):
                r.bad, r.fast = r.bad + 1, 0
            if r.mode == mode and r.bad >= DOWN_AFTER and r.asked is None:
                self._ask(r, ROBUST_MODE)

    @staticmethod
    def _ask(r: _Receiving, mode: int) -> None:
        r.transaction = (r.transaction + 1) % 256
        r.asked, r.tries = mode, 0

    def due(self, session_id: int) -> int:
        """How many items ``take_items`` would give now."""
        link = self._links.get(session_id)
        if link is None:
            return 0
        r = link.receiving
        return (r.confirms > 0) + (r.asked is not None and r.tries < TRIES)

    def take_items(self, session_id: int) -> tuple[RateItem, ...]:
        """What this station has to say to the peer in the robust block it is about to
        send; each call is one try."""
        link = self._links.get(session_id)
        if link is None:
            return ()
        r = link.receiving
        items = []
        if r.confirms:
            r.confirms -= 1
            items.append(
                RateItem(RateCode.CONFIRM, session_id, r.transaction, ROBUST_MODE, FAST_MODE)
            )
        if r.asked is not None:
            if r.tries >= TRIES:
                if r.asked == FAST_MODE:  # it was not to be: later, then
                    r.robust, r.hurdle = 0, min(2 * r.hurdle, LAST_HURDLE)
                r.asked = None
            else:
                r.tries += 1
                items.append(RateItem(RateCode.REQUEST, session_id, r.transaction, r.mode, r.asked))
        return tuple(items)
